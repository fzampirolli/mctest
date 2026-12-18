#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Francisco de Assis Zampirolli (UFABC)
# Máquina do Tempo do Código: licença em LICENSE; créditos em /tutor/creditos.
"""
Proxy mínimo para o Ollama do guiou-Dell, executando no vision.

Arquitetura:
    navegador -> https://vision.ufabc.edu.br/ollama/... (Apache)
              -> http://127.0.0.1:8081 (este proxy)
              -> http://127.0.0.1:11435 (túnel SSH)
              -> http://127.0.0.1:11434 (Ollama no guiou-Dell)

Sem dependências externas: usa só a biblioteca padrão do Python.
Não abre a 11434 na rede e não aceita caminhos arbitrários.

Autenticação:
    TOKENS_FILE   JSON com um token por professor/serviço. O arquivo guarda
                  apenas o SHA-256 do token; o token em claro é mostrado uma
                  única vez por gerar-token.py. Formato:
                      {"tokens": [
                        {"label": "prof-francisco", "sha256": "...",
                         "models": ["qwen3:14b"], "quota_day": 500,
                         "expires": "2027-12-31"}
                      ]}
                  "models" ausente ou ["*"] = todos os modelos;
                  "quota_day": 0 = sem cota diária;
                  "expires" ausente/null = sem validade;
                  "enabled": false revoga sem apagar a entrada.
    PROXY_TOKEN   token único, mantido para compatibilidade. É ignorado quando
                  TOKENS_FILE está definido.
    Sem nenhum dos dois, o proxy fica aberto (não recomendado).

Variáveis de ambiente:
    UPSTREAM          default http://127.0.0.1:11435
    BIND              default 127.0.0.1
    PORT              default 8081
    ALLOWED_ORIGINS   default *  (ex.: https://moodle.ufabc.edu.br,https://fzampirolli.github.io)
    PROXY_TOKEN       default vazio (token único; ver acima)
    TOKENS_FILE       default vazio (tokens por professor; ver acima)
    TIMEOUT           default 120 (segundos)
    UPSTREAM_TOKEN    token enviado ao upstream (quando o upstream é outro proxy,
                      por exemplo o proxy no próprio nó de GPU); nunca é logado
    EXTRA_PATHS       caminhos extras, separados por vírgula, só da lista segura
                      /api/embed, /api/embeddings, /api/ps (use num nó de autoria
                      com embeddings; pull/delete/create nunca são liberados)
    MAX_BODY          default 262144 (bytes)

Exemplo:
    UPSTREAM=http://127.0.0.1:11435 \
    ALLOWED_ORIGINS=https://moodle.ufabc.edu.br \
    TOKENS_FILE=/etc/ollama-proxy/tokens.json \
    python3 proxy_ollama_vision.py
"""

from __future__ import annotations

import errno
import hashlib
import hmac
import json
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, time as dt_time, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = os.environ.get("UPSTREAM", "http://127.0.0.1:11435").rstrip("/")
BIND = os.environ.get("BIND", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8081"))
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("ALLOWED_ORIGINS", "*").split(",")
    if origin.strip()
]
PROXY_TOKEN = os.environ.get("PROXY_TOKEN", "").strip()
TOKENS_FILE = os.environ.get("TOKENS_FILE", "").strip()
UPSTREAM_TOKEN = os.environ.get("UPSTREAM_TOKEN", "").strip()


def upstream_headers() -> dict:
    headers = {"Content-Type": "application/json"}
    if UPSTREAM_TOKEN:
        headers["Authorization"] = "Bearer " + UPSTREAM_TOKEN
    return headers
TIMEOUT = float(os.environ.get("TIMEOUT", "120"))
MAX_BODY = int(os.environ.get("MAX_BODY", str(256 * 1024)))

# Só estes caminhos são encaminhados. Nada de /api/pull, /api/delete etc.
ALLOWED_PATHS = {
    "/healthz",
    "/api/version",
    "/api/tags",
    "/api/chat",
    "/api/generate",
    "/v1/models",
    "/v1/chat/completions",
}

# Extras opcionais (nó de autoria: embeddings da FAQ semântica e /api/ps).
SAFE_EXTRA_PATHS = {"/api/embed", "/api/embeddings", "/api/ps"}
_EXTRA = {p.strip() for p in os.environ.get("EXTRA_PATHS", "").split(",") if p.strip()}
_UNSAFE = _EXTRA - SAFE_EXTRA_PATHS
if _UNSAFE:
    raise SystemExit(f"EXTRA_PATHS com caminho não permitido: {sorted(_UNSAFE)}")
ALLOWED_PATHS |= _EXTRA

# Caminhos que consomem cota e exigem modelo permitido.
INFERENCE_PATHS = {"/api/chat", "/api/generate", "/v1/chat/completions"}

# Listas de modelos que precisam ser filtradas para tokens restritos.
MODEL_LIST_PATHS = {"/api/tags", "/v1/models"}


def normalize_model(name: str) -> str:
    """Ollama trata "modelo" como "modelo:latest"; compare sempre normalizado."""
    name = name.strip()
    if not name or name == "*":
        return name
    return name if ":" in name else name + ":latest"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TokenConfig:
    """Configuração já validada de um token."""

    def __init__(
        self,
        label: str,
        sha256: str,
        models: frozenset[str] | None,
        quota_day: int,
        expires: date | None,
        enabled: bool = True,
    ) -> None:
        self.label = label
        self.sha256 = sha256.lower()
        self.models = models  # None = todos os modelos
        self.quota_day = quota_day
        self.expires = expires
        self.enabled = enabled

    @property
    def unrestricted_models(self) -> bool:
        return self.models is None

    def allows_model(self, model: str) -> bool:
        if self.models is None or "*" in self.models:
            return True
        if not isinstance(model, str) or not model.strip():
            return False
        return normalize_model(model).lower() in self.models


def parse_tokens_document(doc: object) -> list[TokenConfig]:
    """Valida o documento JSON e devolve as configurações normalizadas."""
    if not isinstance(doc, dict):
        raise ValueError("o documento precisa ser um objeto JSON")
    raw_tokens = doc.get("tokens")
    if not isinstance(raw_tokens, list):
        raise ValueError('o campo "tokens" precisa ser uma lista')

    tokens: list[TokenConfig] = []
    labels: set[str] = set()
    for index, item in enumerate(raw_tokens):
        where = f"tokens[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{where}: precisa ser um objeto")

        label = item.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f'{where}: "label" é obrigatório')
        label = label.strip()
        if label in labels:
            raise ValueError(f'{where}: label duplicado: "{label}"')
        labels.add(label)

        digest = item.get("sha256")
        if not isinstance(digest, str):
            raise ValueError(f'{where}: "sha256" é obrigatório')
        digest = digest.strip().lower()
        if digest.startswith("sha256:"):
            digest = digest[7:]
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError(
                f'{where}: "sha256" precisa ter 64 caracteres hexadecimais'
            )

        raw_models = item.get("models", ["*"])
        if raw_models is None:
            models: frozenset[str] | None = None
        elif isinstance(raw_models, list):
            normalized = set()
            for model in raw_models:
                if not isinstance(model, str) or not model.strip():
                    raise ValueError(
                        f'{where}: "models" precisa conter nomes de modelos'
                    )
                normalized.add(normalize_model(model).lower())
            models = None if "*" in normalized else frozenset(normalized)
        else:
            raise ValueError(f'{where}: "models" precisa ser uma lista ou "*"')

        quota_day = item.get("quota_day", 0)
        if (
            isinstance(quota_day, bool)
            or not isinstance(quota_day, int)
            or quota_day < 0
        ):
            raise ValueError(f'{where}: "quota_day" precisa ser inteiro >= 0')

        raw_expires = item.get("expires")
        if raw_expires in (None, ""):
            expires: date | None = None
        elif isinstance(raw_expires, str):
            try:
                expires = date.fromisoformat(raw_expires.strip())
            except ValueError as exc:
                raise ValueError(
                    f'{where}: "expires" deve ser AAAA-MM-DD ou null'
                ) from exc
        else:
            raise ValueError(f'{where}: "expires" deve ser AAAA-MM-DD ou null')

        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f'{where}: "enabled" precisa ser true/false')

        tokens.append(
            TokenConfig(label, digest, models, quota_day, expires, enabled)
        )
    return tokens


class TokenStore:
    """Arquivo de tokens com recarga automática quando muda no disco."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._tokens: list[TokenConfig] = []
        self._signature: tuple[int, int, int] | None = None
        self._last_error: str | None = None
        self._load(initial=True)
        self._warn_permissions()

    def _signature_now(self) -> tuple[int, int, int]:
        st = os.stat(self.path)
        return (st.st_mtime_ns, st.st_size, st.st_ino)

    def _read(self) -> list[TokenConfig]:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.path, flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(
                    "o arquivo de tokens não pode ser um link simbólico"
                ) from exc
            raise
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("o arquivo de tokens precisa ser um arquivo regular")
            with os.fdopen(fd, "r", encoding="utf-8") as handle:
                fd = -1  # fdopen assumiu a responsabilidade de fechar
                doc = json.load(handle)
        finally:
            if fd >= 0:
                os.close(fd)
        return parse_tokens_document(doc)

    def _load(self, initial: bool = False) -> bool:
        signature: tuple[int, int, int] | None = None
        try:
            signature = self._signature_now()
            tokens = self._read()
        except Exception as exc:  # arquivo ausente, JSON inválido, permissão...
            message = str(exc)
            with self._lock:
                self._last_error = message
                # Se o arquivo existe mas está inválido, não tenta reler a cada
                # requisição: guarda a assinatura e espera o admin corrigir.
                if not initial and signature is not None:
                    self._signature = signature
            sys.stderr.write(
                f"[tokens] erro ao carregar {self.path}: {message}\n"
            )
            if initial:
                raise RuntimeError(
                    f"não foi possível carregar TOKENS_FILE={self.path}: {message}"
                ) from exc
            return False
        with self._lock:
            self._tokens = tokens
            self._signature = signature
            self._last_error = None
        if not initial:
            sys.stderr.write(
                f"[tokens] recarregado {self.path}: {len(tokens)} token(s)\n"
            )
        return True

    def maybe_reload(self) -> None:
        try:
            signature = self._signature_now()
        except OSError as exc:
            message = str(exc)
            with self._lock:
                if message != self._last_error:
                    self._last_error = message
                    sys.stderr.write(
                        f"[tokens] não foi possível reler {self.path}: {message}; "
                        "mantendo a última configuração\n"
                    )
            return
        with self._lock:
            current = self._signature
        if signature != current:
            self._load()

    def _warn_permissions(self) -> None:
        try:
            st = os.stat(self.path)
            mode = stat.S_IMODE(st.st_mode)
        except OSError:
            return
        if st.st_uid != 0:
            sys.stderr.write(
                f"[tokens] aviso: {self.path} não pertence a root; "
                "o esperado é root:ollama-proxy, modo 0640\n"
            )
        if mode & 0o007 or mode & 0o020:
            sys.stderr.write(
                f"[tokens] aviso: permissões {mode:04o} em {self.path}; "
                "o esperado é 0640 (root:ollama-proxy)\n"
            )

    def snapshot(self) -> list[TokenConfig]:
        with self._lock:
            return list(self._tokens)

    def count(self) -> int:
        with self._lock:
            return len(self._tokens)

    def authenticate(self, token: str | None) -> tuple[TokenConfig | None, str | None]:
        """Devolve (config, None) ou (None, motivo)."""
        if not token:
            return None, "missing"
        digest = hash_token(token)
        match: TokenConfig | None = None
        # Compara com todas as entradas para não revelar qual label casou pelo tempo.
        for config in self.snapshot():
            if hmac.compare_digest(digest, config.sha256):
                match = config
        if match is None:
            return None, "invalid"
        if not match.enabled:
            return None, "disabled"
        if match.expires is not None and date.today() > match.expires:
            return None, "expired"
        return match, None


class QuotaTracker:
    """Cota diária em memória; zera à meia-noite local."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day = date.today()
        self._used: dict[str, int] = {}

    def consume(self, label: str, limit: int) -> tuple[bool, int]:
        """Devolve (permitido, total_usado_hoje)."""
        with self._lock:
            today = date.today()
            if today != self._day:
                self._day = today
                self._used.clear()
            used = self._used.get(label, 0)
            if limit > 0 and used >= limit:
                return False, used
            self._used[label] = used + 1
            return True, used + 1


def seconds_until_tomorrow() -> int:
    now = datetime.now()
    tomorrow = datetime.combine(now.date() + timedelta(days=1), dt_time.min)
    return max(1, int((tomorrow - now).total_seconds()))


def filter_models_payload(path: str, payload: bytes, config: TokenConfig) -> bytes:
    """Filtra /api/tags ou /v1/models para mostrar só os modelos permitidos."""
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("resposta do upstream não é um objeto JSON")
    if path == "/api/tags":
        models = data.get("models")
        if not isinstance(models, list):
            raise ValueError('resposta sem a lista "models"')
        data["models"] = [
            model
            for model in models
            if isinstance(model, dict)
            and config.allows_model(str(model.get("name", "")))
        ]
    elif path == "/v1/models":
        models = data.get("data")
        if not isinstance(models, list):
            raise ValueError('resposta sem a lista "data"')
        data["data"] = [
            model
            for model in models
            if isinstance(model, dict)
            and config.allows_model(str(model.get("id", "")))
        ]
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def cors_headers(origin: str | None) -> dict[str, str] | None:
    """None = origem não permitida; {} = sem Origin (curl etc.)."""
    if not origin:
        return {}
    if "*" in ALLOWED_ORIGINS:
        return {"Access-Control-Allow-Origin": "*", "Vary": "Origin"}
    if origin in ALLOWED_ORIGINS:
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return None


# Preenchidos em main(). O gerador importa este módulo sem iniciar o servidor.
TOKEN_STORE: TokenStore | None = None
QUOTA = QuotaTracker()
SINGLE_TOKEN_CONFIG = TokenConfig(
    "token-unico", "0" * 64, None, 0, None
)
ANONYMOUS_CONFIG = TokenConfig("anonimo", "0" * 64, None, 0, None)
AUTH_MODE = "none"


class Handler(BaseHTTPRequestHandler):
    server_version = "ollama-proxy/0.2"
    sys_version = ""

    # ---------- utilidades ----------
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(
            "%s [%s] %s\n"
            % (time.strftime("%Y-%m-%d %H:%M:%S"), self.address_string(), fmt % args)
        )

    def _origin_headers(self) -> dict[str, str] | None:
        return cors_headers(self.headers.get("Origin"))

    def _send_json(
        self,
        status: int,
        payload: dict,
        origin: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        headers = cors_headers(origin)
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _client_token(self) -> str | None:
        header = self.headers.get("Authorization", "")
        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        token = parts[1].strip()
        return token or None

    def _authorize(self) -> tuple[TokenConfig | None, tuple[int, dict] | None]:
        if TOKEN_STORE is not None:
            TOKEN_STORE.maybe_reload()
            config, reason = TOKEN_STORE.authenticate(self._client_token())
            if config is not None:
                return config, None
            if reason in ("missing", "invalid"):
                return None, (401, {"error": "token ausente ou inválido"})
            if reason == "expired":
                return None, (403, {"error": "token expirado"})
            return None, (403, {"error": "token desabilitado"})
        if PROXY_TOKEN:
            token = self._client_token()
            if token is None or not hmac.compare_digest(token, PROXY_TOKEN):
                return None, (401, {"error": "token ausente ou inválido"})
            return SINGLE_TOKEN_CONFIG, None
        return ANONYMOUS_CONFIG, None

    def _preflight(self) -> None:
        origin = self.headers.get("Origin")
        headers = cors_headers(origin)
        if headers is None:
            self._send_json(403, {"error": "origem não permitida", "origin": origin}, origin)
            return
        self.send_response(204)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- verbos ----------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self._preflight()

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def _handle(self, method: str) -> None:
        start = time.monotonic()
        origin = self.headers.get("Origin")
        path = self.path.split("?", 1)[0]

        if path not in ALLOWED_PATHS:
            self._send_json(
                404,
                {"error": "caminho não permitido", "path": path, "allowed": sorted(ALLOWED_PATHS)},
                origin,
            )
            return

        if cors_headers(origin) is None:
            self._send_json(
                403,
                {"error": "origem não permitida", "origin": origin, "allowed_origins": ALLOWED_ORIGINS},
                origin,
            )
            return

        # Health check fica sem token para facilitar monitoramento local/systemd.
        if path == "/healthz" and method == "GET":
            self._health(origin)
            return

        config, denial = self._authorize()
        if denial is not None:
            status, payload = denial
            self._send_json(status, payload, origin)
            return
        assert config is not None

        body = b""
        if method == "POST":
            content_type = (self.headers.get("Content-Type") or "").lower()
            if "application/json" not in content_type:
                self._send_json(415, {"error": "use Content-Type: application/json"}, origin)
                return

            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                self._send_json(400, {"error": "corpo vazio"}, origin)
                return
            if length > MAX_BODY:
                self._send_json(413, {"error": "corpo grande demais", "max_body": MAX_BODY}, origin)
                return

            body = self.rfile.read(length)
            try:
                data = json.loads(body)
            except json.JSONDecodeError as exc:
                self._send_json(400, {"error": "JSON inválido", "detail": str(exc)}, origin)
                return

            if not isinstance(data, dict):
                self._send_json(400, {"error": "o JSON precisa ser um objeto"}, origin)
                return

            # O tester usa stream=false. Streaming fica para uma fase futura.
            if data.get("stream") is True:
                self._send_json(
                    400,
                    {"error": "stream=true não suportado neste proxy; use stream=false"},
                    origin,
                )
                return

            if path in INFERENCE_PATHS:
                model = data.get("model")
                if not isinstance(model, str) or not model.strip():
                    self._send_json(400, {"error": "campo model obrigatório"}, origin)
                    return
                if not config.allows_model(model):
                    self._send_json(
                        403,
                        {
                            "error": "modelo não permitido para este token",
                            "model": model,
                        },
                        origin,
                    )
                    return
                allowed, used = QUOTA.consume(config.label, config.quota_day)
                if not allowed:
                    self._send_json(
                        429,
                        {
                            "error": "cota diária excedida",
                            "label": config.label,
                            "quota_day": config.quota_day,
                            "used": used,
                        },
                        origin,
                        extra_headers={"Retry-After": str(seconds_until_tomorrow())},
                    )
                    return

            body = json.dumps(data, ensure_ascii=False).encode("utf-8")

        request = urllib.request.Request(
            UPSTREAM + path,
            data=body if method == "POST" else None,
            method=method,
            headers=upstream_headers(),
        )

        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                status = response.status
                payload = response.read()
                content_type = response.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as exc:
            status = exc.code
            payload = exc.read()
            content_type = exc.headers.get("Content-Type", "application/json")
        except urllib.error.URLError as exc:
            self._send_json(
                502,
                {
                    "error": "upstream indisponível",
                    "detail": str(exc.reason),
                    "upstream": UPSTREAM,
                    "hint": "confira o túnel SSH 127.0.0.1:11435 e o Ollama no guiou-Dell",
                },
                origin,
            )
            return
        except Exception as exc:  # timeout, conexão fechada etc.
            self._send_json(
                502,
                {"error": "falha ao falar com o upstream", "detail": str(exc), "upstream": UPSTREAM},
                origin,
            )
            return

        if path in MODEL_LIST_PATHS and not config.unrestricted_models:
            try:
                payload = filter_models_payload(path, payload, config)
                content_type = "application/json; charset=utf-8"
            except Exception as exc:
                self._send_json(
                    502,
                    {
                        "error": "não foi possível filtrar a lista de modelos",
                        "detail": str(exc),
                    },
                    origin,
                )
                return

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        headers = cors_headers(origin)
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
        self.end_headers()
        if method != "HEAD" and payload:
            self.wfile.write(payload)

        elapsed = (time.monotonic() - start) * 1000
        self.log_message(
            "%s %s [%s] -> %s (%.0f ms)", method, path, config.label, status, elapsed
        )

    def _health(self, origin: str | None) -> None:
        try:
            with urllib.request.urlopen(urllib.request.Request(UPSTREAM + "/api/version", headers=upstream_headers()),
                                        timeout=5) as response:
                data = json.loads(response.read() or b"{}")
            self._send_json(
                200,
                {
                    "ok": True,
                    "upstream": UPSTREAM,
                    "version": data.get("version"),
                    "auth": AUTH_MODE,
                },
                origin,
            )
        except Exception as exc:
            self._send_json(
                503,
                {"ok": False, "upstream": UPSTREAM, "error": str(exc)},
                origin,
            )


def main() -> None:
    global TOKEN_STORE, AUTH_MODE
    if TOKENS_FILE:
        try:
            TOKEN_STORE = TokenStore(TOKENS_FILE)
        except Exception as exc:
            sys.exit(f"ERRO: {exc}")
        AUTH_MODE = "tokens_file"
        if PROXY_TOKEN:
            print(
                "aviso: TOKENS_FILE tem precedência; PROXY_TOKEN será ignorado",
                file=sys.stderr,
                flush=True,
            )
        auth_detail = f"{TOKEN_STORE.count()} token(s) em {TOKENS_FILE}"
    elif PROXY_TOKEN:
        AUTH_MODE = "single_token"
        auth_detail = "token único (PROXY_TOKEN)"
    else:
        AUTH_MODE = "none"
        auth_detail = "SEM AUTENTICAÇÃO"
        print(
            "ATENÇÃO: nenhum token configurado; o proxy está aberto.",
            file=sys.stderr,
            flush=True,
        )

    server = ThreadingHTTPServer((BIND, PORT), Handler)
    server.daemon_threads = True
    print(
        f"ollama-proxy ouvindo em http://{BIND}:{PORT} -> {UPSTREAM} "
        f"(origins={ALLOWED_ORIGINS}, auth={auth_detail})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
