#!/usr/bin/env bash
# =============================================================================
# incluir-no-ia-servidor.sh: inclui um nó de GPU (Ollama) no assistente de IA
# de "Editar questão" (5.4) do MCTest. Execute NO SERVIDOR MCTEST, como root.
# Por padrão é dry-run e não altera nada. O par deste script é
# instalar-no-ia.sh, que roda no nó.
#
# O script:
#   1. mantém o túnel ssh até o nó:
#        direto   serviço ollama-tunnel-<nome> (ssh -L 127.0.0.1:<porta> -> nó:11500).
#                 A chave fica em /etc/ollama-tunnel-<nome>/ (o mesmo formato do dell).
#        reverso  o nó abre o túnel. Aqui só se autoriza a chave do nó no usuário
#                 ollama-node, que pode escutar apenas em 127.0.0.1:<porta>.
#   2. testa o nó pelo túnel: 401 sem token, 200 com token e o modelo presente;
#   3. acrescenta ou atualiza o nó em MCTEST_AI_NODES no _settings.env (com
#      backup). O token é lido de um arquivo e nunca aparece na tela;
#   4. com --reiniciar, encerra o Django da porta 8080. O watchdog do cron o
#      sobe de novo em cerca de 65 s, já com o env novo.
#
# Uso:
#   sudo bash incluir-no-ia-servidor.sh --listar
#   sudo bash incluir-no-ia-servidor.sh --nome lab2 --host 10.0.0.7 \
#        --label "RTX 4090 24 GB" --token-file ~operador/ollama-node-token-lab2.txt [--apply]
#   sudo bash incluir-no-ia-servidor.sh --nome titan --modo reverso --porta 11451 \
#        --chave-no titan.pub --label "GTX TITAN X 12 GB" --token-file ... [--apply]
#   sudo bash incluir-no-ia-servidor.sh --remover lab2 [--apply]
#
# Opções:
#   --nome N           id do nó (minúsculas, números, - ou _). É o "id" em MCTEST_AI_NODES.
#   --label TEXTO      o que a página mostra (só a GPU, ex.: "RTX 2000 Ada 16 GB")
#   --modelo M         modelo padrão do nó (padrão gemma4:12b)
#   --token-file F     arquivo com o token do proxy do nó (/root/ollama-node-token-<nome>.txt no nó)
#   --modo direto|reverso   (padrão direto)
#   --host H           (direto) IP ou nome do nó
#   --usuario-no U     (direto) padrão ollama-tunnel
#   --porta-no P       (direto) porta do proxy no nó, padrão 11500
#   --known-hosts F    (direto) known_hosts com a chave do nó. Sem ele, o script
#                      faz ssh-keyscan e pede confirmação da impressão digital.
#   --porta P          porta local 127.0.0.1:P (direto: automática a partir de 11436;
#                      reverso: obrigatória, a mesma dada ao nó)
#   --chave-no F       (reverso) chave pública do nó
#   --ip-no IPs        (reverso) só aceita a chave do nó vindo destes IPs (from="...");
#                      use se o IP de saída do nó for fixo
#   --primeiro         põe o nó no início da lista (vira o padrão da página)
#   --env F            padrão /home/operador/PycharmProjects/_settings.env
#   --reiniciar        reinicia o Django ao final (só com --apply)
#   --apply            aplica
# =============================================================================
set -euo pipefail

APPLY=0; ACTION=add
NAME=""; LABEL=""; MODEL="gemma4:12b"; TOKEN_FILE=""
MODE=direto; HOST=""; NODE_USER=ollama-tunnel; NODE_PORT=11500; KNOWN_HOSTS_SRC=""
LOCAL_PORT=""; NODE_PUB=""; NODE_IPS=""; FIRST=0; RESTART=0
ENV_FILE=/home/operador/PycharmProjects/_settings.env
DJANGO_PORT=8080
REV_USER=ollama-node; REV_HOME=/var/lib/ollama-node

die() { echo "ERRO: $*" >&2; exit 1; }
say() { echo "  $*"; }
plan() { echo "  + $*"; }

# Acrescenta ou substitui (mesma chave) uma linha em authorized_keys, com backup.
ak_upsert() {  # ak_upsert <arquivo> <linha> <blob da chave> <dono> <descrição>
  local ak="$1" line="$2" blob="$3" owner="$4" what="$5" verb=acrescentar shown
  shown=$(printf '%s' "$line" | sed -E 's/ ([a-z0-9-]+) ([A-Za-z0-9+\/=]{12})[A-Za-z0-9+\/=]*/ \1 \2…/')
  if [ -f "$ak" ] && grep -qxF "$line" "$ak"; then say "$what: já autorizada exatamente assim"; return 0; fi
  [ -f "$ak" ] && grep -qF "$blob" "$ak" && verb=substituir
  if [ "$APPLY" -eq 1 ]; then
    cp -p "$ak" "$ak.bak-$(date +%Y%m%d%H%M%S)"
    { grep -vF "$blob" "$ak" || true; printf '%s\n' "$line"; } > "$ak.tmp"
    chown "$owner:$owner" "$ak.tmp"; chmod 600 "$ak.tmp"; mv "$ak.tmp" "$ak"
    say "$what: linha gravada ($verb): $shown"
  else plan "$verb em $ak: $shown"; fi
}
valid_ips() { case "$1" in *[!0-9A-Fa-f.:/,]*) die "lista de IPs inválida: $1 (ex.: 177.104.60.18 ou 10.0.0.0/24,10.0.1.5)" ;; esac; }

# Restringe no sshd o usuário do túnel a UM sentido de encaminhamento
# (a opção port-forwarding das authorized_keys libera -L e -R juntos).
sshd_lock() {  # sshd_lock <usuário> <local|remote>
  local u="$1" dir="$2" f="/etc/ssh/sshd_config.d/mctest-ia-$1.conf"
  if [ ! -f /etc/ssh/sshd_config ]; then
    [ "$APPLY" -eq 1 ] && die "não há servidor ssh aqui (instale openssh-server)"
    echo "  AVISO: não há servidor ssh aqui (openssh-server); o túnel precisa dele" >&2; return 0
  fi
  if ! grep -qiE '^\s*Include\s+/etc/ssh/sshd_config\.d/' /etc/ssh/sshd_config 2>/dev/null; then
    echo "  AVISO: o sshd_config não inclui sshd_config.d; acrescente à mão no FIM do sshd_config:" >&2
    printf '    Match User %s\n      AllowTcpForwarding %s\n      X11Forwarding no\n      AllowAgentForwarding no\n      PermitTTY no\n      ForceCommand /usr/sbin/nologin\n' "$u" "$dir" >&2
    return 0
  fi
  if [ "$(sshd -T -C "user=$u,host=x,addr=127.0.0.1" 2>/dev/null | awk '/^allowtcpforwarding /{print $2}')" = "$dir" ] && [ -f "$f" ]; then
    say "sshd já restringe $u a AllowTcpForwarding $dir"; return 0
  fi
  if [ "$APPLY" -eq 0 ]; then plan "$f: Match User $u -> AllowTcpForwarding $dir, sem TTY/X11/agent; sshd -t e reload"; return 0; fi
  printf '# gerado por ia_nos (MCTest): túnel de IA, um só sentido de encaminhamento\nMatch User %s\n    AllowTcpForwarding %s\n    X11Forwarding no\n    AllowAgentForwarding no\n    PermitTTY no\n    ForceCommand /usr/sbin/nologin\n' "$u" "$dir" > "$f"
  chmod 644 "$f"
  if ! sshd -t 2>/dev/null; then rm -f "$f"; die "sshd -t recusou $f (removido; nada mudou no sshd)"; fi
  [ "$(sshd -T -C "user=$u,host=x,addr=127.0.0.1" | awk '/^allowtcpforwarding /{print $2}')" = "$dir" ] \
    || { rm -f "$f"; die "a regra Match de $f não se aplicou (removida)"; }
  systemctl reload ssh 2>/dev/null || systemctl reload sshd
  say "sshd: $u só pode AllowTcpForwarding $dir (sessões abertas não caem)"
}
while [ $# -gt 0 ]; do
  case "$1" in
    --nome|--name) NAME="${2:?}"; shift 2 ;;
    --label) LABEL="${2:?}"; shift 2 ;;
    --modelo) MODEL="${2:?}"; shift 2 ;;
    --token-file) TOKEN_FILE="${2:?}"; shift 2 ;;
    --modo) MODE="${2:?}"; shift 2 ;;
    --host) HOST="${2:?}"; shift 2 ;;
    --usuario-no) NODE_USER="${2:?}"; shift 2 ;;
    --porta-no) NODE_PORT="${2:?}"; shift 2 ;;
    --known-hosts) KNOWN_HOSTS_SRC="${2:?}"; shift 2 ;;
    --porta) LOCAL_PORT="${2:?}"; shift 2 ;;
    --chave-no) NODE_PUB="${2:?}"; shift 2 ;;
    --ip-no) NODE_IPS="${2:?}"; shift 2 ;;
    --primeiro) FIRST=1; shift ;;
    --env) ENV_FILE="${2:?}"; shift 2 ;;
    --reiniciar) RESTART=1; shift ;;
    --listar) ACTION=list; shift ;;
    --remover) ACTION=remove; NAME="${2:?}"; shift 2 ;;
    --apply) APPLY=1; shift ;;
    -h|--help) sed -n '2,48p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "opção desconhecida: $1 (veja --help)" ;;
  esac
done
[ -f "$ENV_FILE" ] || die "não encontrei $ENV_FILE (use --env)"

# Lê/grava MCTEST_AI_NODES no _settings.env. Tokens nunca são impressos.
envtool() {  # envtool list | ports | remove <id> | upsert <id> <label> <url> <model> <tokenfile> <first>
  python3 - "$ENV_FILE" "$@" <<'PY'
import json, os, re, shutil, sys, time
path, cmd, args = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(path, encoding='utf-8').read()
rx = re.compile(r"^(?:export\s+)?MCTEST_AI_NODES=(['\"]?)(.*)\1\s*$", re.M)
m = rx.search(text)
nodes = []
if m and m.group(2).strip():
    try:
        nodes = json.loads(m.group(2))
    except ValueError:
        sys.exit("ERRO: MCTEST_AI_NODES no env não é JSON válido; corrija à mão antes")
if cmd == 'list':
    if not nodes:
        print("  (nenhum nó em MCTEST_AI_NODES)")
    for i, n in enumerate(nodes):
        print("  %s %-10s %-24s %-26s %-14s token:%s" % ('*' if i == 0 else ' ', n.get('id'), n.get('label'),
              n.get('url'), n.get('model'), 'sim' if n.get('token') else 'não'))
    sys.exit(0)
if cmd == 'ports':
    for n in nodes:
        p = re.search(r':(\d+)/?$', str(n.get('url', '')))
        if p: print(p.group(1))
    sys.exit(0)
if cmd == 'has':
    sys.exit(0 if any(n.get('id') == args[0] for n in nodes) else 1)
if cmd == 'remove':
    new = [n for n in nodes if n.get('id') != args[0]]
    if len(new) == len(nodes):
        sys.exit("ERRO: nó %s não está em MCTEST_AI_NODES" % args[0])
    nodes = new
elif cmd == 'upsert':
    nid, label, url, model, tokfile, first = args
    token = open(tokfile, encoding='utf-8').read().strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-.~+/=]{16,200}", token):
        sys.exit("ERRO: o arquivo de token não parece um token válido")
    node = {'id': nid, 'label': label, 'url': url, 'token': token, 'model': model}
    old = [i for i, n in enumerate(nodes) if n.get('id') == nid]
    if old and first != '1':
        nodes[old[0]] = node
    else:
        nodes = [n for n in nodes if n.get('id') != nid]
        nodes = [node] + nodes if first == '1' else nodes + [node]
value = json.dumps(nodes, ensure_ascii=False)
if "'" in value:
    sys.exit("ERRO: aspas simples no label/modelo não são aceitas")
line = "export MCTEST_AI_NODES='%s'" % value
text = rx.sub(lambda _: line, text, count=1) if m else text.rstrip('\n') + '\n' + line + '\n'
bak = '%s.bak-%s' % (path, time.strftime('%Y%m%d%H%M%S'))
shutil.copy2(path, bak)
tmp = path + '.tmp'
with open(tmp, 'w', encoding='utf-8') as f:
    f.write(text)
shutil.copystat(path, tmp)
st = os.stat(path); os.chown(tmp, st.st_uid, st.st_gid)
os.replace(tmp, path)
print("  %s atualizado (backup %s)" % (path, os.path.basename(bak)))
PY
}

# Testa o nó: 401 sem token, 200 com token e modelo presente. O token vem do arquivo.
probe() {  # probe <url> <tokenfile> <model>
  python3 - "$@" <<'PY'
import json, sys, urllib.error, urllib.request
url, tokfile, model = sys.argv[1:]
token = open(tokfile, encoding='utf-8').read().strip()
def get(path, tok=None):
    h = {'Authorization': 'Bearer ' + tok} if tok else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(url + path, headers=h), timeout=8) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, str(e)
c, _ = get('/api/version')
if c == 0:
    sys.exit("  túnel sem resposta em %s" % url)
print("  sem token: HTTP %s %s" % (c, '(ok)' if c == 401 else '(ATENÇÃO: esperado 401; o nó está sem proxy com token?)'))
c, data = get('/api/tags', token)
if c != 200:
    sys.exit("  com token: HTTP %s: token errado ou proxy sem /api/tags" % c)
names = [m.get('name') for m in data.get('models', [])]
want = model if ':' in model else model + ':latest'
print("  com token: HTTP 200; modelos: %s" % ', '.join(names))
if want not in names:
    sys.exit("  o modelo %s não está no nó (no nó: ollama pull %s)" % (model, model))
c, _ = get('/api/ps', token)
if c != 200:
    print("  AVISO: /api/ps respondeu %s; a página não mostrará a VRAM em uso (EXTRA_PATHS=/api/ps no nó)" % c)
PY
}

restart_django() {
  local pids
  pids=$(ss -tlnpH "sport = :$DJANGO_PORT" 2>/dev/null | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u || true)
  if [ -z "$pids" ]; then say "nada escuta na porta $DJANGO_PORT; o Django sobe com o env novo quando o cron o iniciar"; return; fi
  if [ "$APPLY" -eq 1 ]; then
    # shellcheck disable=SC2086
    kill -TERM $pids
    say "Django (pid $pids) encerrado; o watchdog do cron o reinicia em cerca de 65 s"
  else plan "encerrar o Django (pid $pids) para reler o env"; fi
}

case "$ACTION" in
list)
  echo "== Nós em MCTEST_AI_NODES ($ENV_FILE); * = padrão =="
  envtool list
  echo "== Túneis =="
  systemctl list-units --all --no-legend 'ollama-tunnel-*' 2>/dev/null | sed 's/^/  /' || true
  if [ -f "$REV_HOME/.ssh/authorized_keys" ]; then
    grep -o 'permitlisten="[^"]*".* mctest-ia-.*' "$REV_HOME/.ssh/authorized_keys" \
      | sed -E 's/ (ssh-[a-z0-9]+) [A-Za-z0-9+\/=]+ / \1 … /; s/^/  reverso: /' || true
  fi
  exit 0 ;;
remove)
  case "$NAME" in ''|*[!a-z0-9_-]*) die "nome inválido" ;; esac
  [ "$APPLY" -eq 1 ] || echo "(dry-run: nada será alterado; acrescente --apply)"
  [ "$APPLY" -eq 0 ] || [ "$(id -u)" -eq 0 ] || die "--apply exige root"
  if envtool has "$NAME"; then
    if [ "$APPLY" -eq 1 ]; then envtool remove "$NAME"; else plan "tirar $NAME de MCTEST_AI_NODES"; fi
  else say "$NAME não está em MCTEST_AI_NODES"; fi
  if [ -f "/etc/systemd/system/ollama-tunnel-$NAME.service" ]; then
    if [ "$APPLY" -eq 1 ]; then
      systemctl disable --now "ollama-tunnel-$NAME" >/dev/null 2>&1 || true
      rm -f "/etc/systemd/system/ollama-tunnel-$NAME.service"; systemctl daemon-reload
      say "túnel ollama-tunnel-$NAME removido (a chave em /etc/ollama-tunnel-$NAME foi mantida)"
    else plan "parar e remover o serviço ollama-tunnel-$NAME"; fi
  fi
  AKR="$REV_HOME/.ssh/authorized_keys"
  if [ -f "$AKR" ] && grep -q " mctest-ia-$NAME\$" "$AKR"; then
    if [ "$APPLY" -eq 1 ]; then
      cp -p "$AKR" "$AKR.bak-$(date +%Y%m%d%H%M%S)"
      grep -v " mctest-ia-$NAME\$" "$AKR" > "$AKR.tmp" || true
      chown "$REV_USER:$REV_USER" "$AKR.tmp"; chmod 600 "$AKR.tmp"; mv "$AKR.tmp" "$AKR"
      say "chave reversa de $NAME revogada (um túnel já aberto só cai quando reconectar)"
    else plan "revogar a chave reversa mctest-ia-$NAME"; fi
  fi
  if [ "$RESTART" -eq 1 ]; then restart_django; fi
  exit 0 ;;
esac

# ------------------------------------------------------------------ incluir
case "$NAME" in ''|*[!a-z0-9_-]*) die "informe --nome com letras minúsculas, números, - ou _" ;; esac
case "$MODE" in direto|reverso) ;; *) die "--modo deve ser direto ou reverso" ;; esac
[ -z "$NODE_IPS" ] || valid_ips "$NODE_IPS"
case "$MODEL" in ''|*[!A-Za-z0-9._:/-]*) die "--modelo inválido" ;; esac
[ -n "$LABEL" ] || LABEL="$NAME"
case "$LABEL" in *\'*|*\"*|*\\*) die "--label sem aspas nem barra invertida" ;; esac
[ "${#LABEL}" -le 80 ] || die "--label com mais de 80 caracteres"
case "$NODE_PORT" in ''|*[!0-9]*) die "--porta-no inválida" ;; esac
case "$NODE_USER" in ''|*[!a-z0-9_-]*) die "--usuario-no inválido" ;; esac
if [ "$APPLY" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "--apply exige root"
  [ -n "$TOKEN_FILE" ] || die "--apply exige --token-file (o token do proxy do nó)"
else
  echo "(dry-run: nada será alterado; acrescente --apply)"
fi
if [ -n "$TOKEN_FILE" ]; then
  [ -r "$TOKEN_FILE" ] || die "não consigo ler $TOKEN_FILE"
  case "$(stat -c %a "$TOKEN_FILE")" in ?00) ;; *) die "$TOKEN_FILE pode ser lido por outros usuários: chmod 600 $TOKEN_FILE" ;; esac
fi
case "$(stat -c %a "$ENV_FILE")" in *[4567]) echo "  AVISO: $ENV_FILE é legível por todos (tem senhas e tokens): chmod 640 $ENV_FILE" >&2 ;; esac

port_busy() { ss -tlnH "sport = :$1" 2>/dev/null | grep -q .; }
UNIT="/etc/systemd/system/ollama-tunnel-$NAME.service"
CONF="/etc/ollama-tunnel-$NAME"
KEY="$CONF/tunnel_ed25519"

if [ -z "$LOCAL_PORT" ]; then
  [ "$MODE" = reverso ] && die "--porta é obrigatória no modo reverso (a mesma dada ao nó)"
  if [ -f "$UNIT" ]; then
    LOCAL_PORT=$(grep -o -- '-L 127.0.0.1:[0-9]*' "$UNIT" | grep -o '[0-9]*$' || true)
  fi
  if [ -z "$LOCAL_PORT" ]; then
    USED=" $(envtool ports | tr '\n' ' ') "
    for p in $(seq 11436 11499); do
      case "$USED" in *" $p "*) continue ;; esac
      port_busy "$p" || { LOCAL_PORT=$p; break; }
    done
    [ -n "$LOCAL_PORT" ] || die "nenhuma porta livre em 11436–11499"
  fi
fi
case "$LOCAL_PORT" in *[!0-9]*) die "--porta inválida" ;; esac
URL="http://127.0.0.1:$LOCAL_PORT"
echo "== Nó $NAME ($MODE): $URL, label \"$LABEL\", modelo $MODEL =="
if ! getent passwd "${MCTEST_SANDBOX_USER:-mctest-sbx}" >/dev/null; then
  echo "  AVISO: o sandbox não está configurado: o código proposto pela IA não será testado no servidor" >&2
  echo "  (a página avisa). Configure-o com: sudo bash ia_nos/instalar-sandbox-servidor.sh --apply" >&2
fi
if envtool has "$NAME"; then say "$NAME já está em MCTEST_AI_NODES: será atualizado"; fi

# ------------------------------------------------------------------ 1. túnel
if [ "$MODE" = direto ]; then
  case "$HOST" in ''|*[!A-Za-z0-9.:-]*) die "--host obrigatório no modo direto" ;; esac
  echo "== 1. Túnel: $URL -> $NODE_USER@$HOST -> 127.0.0.1:$NODE_PORT =="
  if port_busy "$LOCAL_PORT" && ! systemctl is-active --quiet "ollama-tunnel-$NAME" 2>/dev/null; then
    die "a porta $LOCAL_PORT já está em uso por outro processo"
  fi
  if timeout 4 bash -c "</dev/tcp/$HOST/22" 2>/dev/null; then say "porta 22 do nó alcançável"
  else echo "  AVISO: $HOST:22 não respondeu (firewall?). Se o nó não é alcançável, use --modo reverso" >&2; fi
  if ! getent passwd ollama-tunnel >/dev/null; then
    if [ "$APPLY" -eq 1 ]; then
      useradd --system --home-dir /var/lib/ollama-tunnel --create-home --shell /usr/sbin/nologin ollama-tunnel
    else plan "usuário de sistema ollama-tunnel (roda o ssh dos túneis)"; fi
  fi
  if [ "$APPLY" -eq 1 ]; then install -d -m 750 -o root -g ollama-tunnel "$CONF"
  elif [ ! -d "$CONF" ]; then plan "$CONF (750 root:ollama-tunnel)"; fi
  if [ -n "$KNOWN_HOSTS_SRC" ]; then
    [ -f "$KNOWN_HOSTS_SRC" ] || die "known_hosts não encontrado: $KNOWN_HOSTS_SRC"
    say "host key do nó:"; ssh-keygen -lf "$KNOWN_HOSTS_SRC" | sed 's/^/    /'
    if [ "$APPLY" -eq 1 ]; then install -m 644 "$KNOWN_HOSTS_SRC" "$CONF/known_hosts"
    else plan "copiar $KNOWN_HOSTS_SRC para $CONF/known_hosts"; fi
  elif [ ! -s "$CONF/known_hosts" ]; then
    SCAN=$(ssh-keyscan -T 5 -t ed25519 "$HOST" 2>/dev/null || true)
    if [ -z "$SCAN" ]; then
      [ "$APPLY" -eq 1 ] && die "ssh-keyscan não obteve a chave de $HOST:22"
      echo "  AVISO: ssh-keyscan não obteve a chave de $HOST:22" >&2
    else
      echo "  host key de $HOST obtida por ssh-keyscan:"
      printf '%s\n' "$SCAN" | ssh-keygen -lf - | sed 's/^/    /'
      echo "  Confira NO NÓ: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"
      if [ "$APPLY" -eq 1 ]; then
        read -r -p "  A impressão digital confere? [s/N] " ok
        case "$ok" in s|S|sim|y|Y) ;; *) die "cancelado: host key não confirmada" ;; esac
        printf '%s\n' "$SCAN" > "$CONF/known_hosts"; chmod 644 "$CONF/known_hosts"
      else plan "gravar a host key em $CONF/known_hosts (pede confirmação)"; fi
    fi
  fi
  if [ ! -f "$KEY" ]; then
    if [ "$APPLY" -eq 1 ]; then
      ssh-keygen -q -t ed25519 -N '' -C "mctest-ia-$NAME" -f "$KEY"
      chown ollama-tunnel:ollama-tunnel "$KEY" "$KEY.pub"; chmod 600 "$KEY"; chmod 644 "$KEY.pub"
      say "chave nova: $KEY"
    else plan "gerar a chave $KEY"; fi
  fi
  UNIT_TEXT="[Unit]
Description=Túnel SSH do MCTest para o nó de IA $NAME ($HOST)
After=network-online.target
Wants=network-online.target

[Service]
User=ollama-tunnel
Group=ollama-tunnel
ExecStart=/usr/bin/ssh -N -T -p 22 \\
  -o ExitOnForwardFailure=yes -o BatchMode=yes \\
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \\
  -o StrictHostKeyChecking=yes \\
  -o UserKnownHostsFile=$CONF/known_hosts \\
  -i $KEY \\
  -L 127.0.0.1:$LOCAL_PORT:127.0.0.1:$NODE_PORT \\
  $NODE_USER@$HOST
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadOnlyPaths=$CONF

[Install]
WantedBy=multi-user.target"
  if [ "$APPLY" -eq 0 ]; then
    plan "escrever $UNIT:"; printf '%s\n' "$UNIT_TEXT" | sed 's/^/      /'
    plan "subir o túnel, testar o nó e gravar o nó em $ENV_FILE"
    if [ "$RESTART" -eq 1 ]; then restart_django; fi
    exit 0
  fi
  if [ -f "$UNIT" ]; then cp -p "$UNIT" "/root/$(basename "$UNIT").bak-$(date +%Y%m%d%H%M%S)"; fi
  printf '%s\n' "$UNIT_TEXT" > "$UNIT"; chmod 644 "$UNIT"
  systemctl daemon-reload
  systemctl restart "ollama-tunnel-$NAME"
  code=000
  for _ in $(seq 1 10); do
    sleep 1
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$URL/api/version" || true)
    [ "$code" = 401 ] || [ "$code" = 200 ] && break
  done
  if [ "$code" != 401 ] && [ "$code" != 200 ]; then
    systemctl disable --now "ollama-tunnel-$NAME" >/dev/null 2>&1 || true
    echo "O túnel não subiu (HTTP $code). Na primeira vez, autorize esta chave no nó:"
    echo; cat "$KEY.pub"; echo
    echo "No nó, salve a linha acima em mctest-$NAME.pub e rode:"
    SRC_IP=$(ip route get "$HOST" 2>/dev/null | grep -o 'src [0-9a-fA-F.:]*' | cut -d' ' -f2 || true)
    echo "  sudo bash instalar-no-ia.sh --nome $NAME --chave-servidor mctest-$NAME.pub --ip-servidor ${SRC_IP:-<IP do MCTest>} --apply"
    echo "(${SRC_IP:+$SRC_IP é o IP de saída deste servidor; }se houver NAT no caminho, use o IP que o nó vê)"
    echo "Depois repita este comando. Diagnóstico: journalctl -u ollama-tunnel-$NAME -n 20"
    exit 1
  fi
  systemctl enable "ollama-tunnel-$NAME" >/dev/null
  say "túnel no ar (serviço ollama-tunnel-$NAME)"
else
  # ---------------------------------------------------------------- reverso
  [ "$LOCAL_PORT" -ge 11436 ] && [ "$LOCAL_PORT" -le 11499 ] || die "--porta fora de 11436–11499"
  echo "== 1. Túnel reverso: o nó abre $REV_USER@$(hostname -f 2>/dev/null || hostname) e escuta aqui em $URL =="
  AKR="$REV_HOME/.ssh/authorized_keys"
  if sshd -T 2>/dev/null | grep -qiE '^allowtcpforwarding (no|local)'; then
    die "o sshd tem AllowTcpForwarding no/local; o modo reverso precisa de yes ou remote"
  fi
  if sshd -T 2>/dev/null | grep -qiE '^(allowusers|allowgroups) '; then
    echo "  AVISO: o sshd tem AllowUsers/AllowGroups; inclua $REV_USER:" >&2
    sshd -T 2>/dev/null | grep -iE '^(allowusers|allowgroups) ' >&2
  fi
  if ! getent passwd "$REV_USER" >/dev/null; then
    if [ "$APPLY" -eq 1 ]; then
      useradd --system --create-home --home-dir "$REV_HOME" --shell /usr/sbin/nologin "$REV_USER"
    else plan "usuário de sistema $REV_USER (sem shell, sem senha, home $REV_HOME)"; fi
  fi
  sshd_lock "$REV_USER" remote
  if [ "$APPLY" -eq 1 ]; then
    REV_HOME=$(getent passwd "$REV_USER" | cut -d: -f6); AKR="$REV_HOME/.ssh/authorized_keys"
    install -d -m 700 -o "$REV_USER" -g "$REV_USER" "$REV_HOME/.ssh"
    [ -f "$AKR" ] || install -m 600 -o "$REV_USER" -g "$REV_USER" /dev/null "$AKR"
  fi
  if [ -n "$NODE_PUB" ]; then
    [ -f "$NODE_PUB" ] || die "chave não encontrada: $NODE_PUB"
    [ "$(grep -cvE '^\s*(#|$)' "$NODE_PUB")" -eq 1 ] || die "o arquivo deve ter exatamente uma chave"
    read -r KTYPE KBLOB _ < <(grep -vE '^\s*(#|$)' "$NODE_PUB")
    case "$KTYPE" in ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) ;; *) die "tipo de chave inesperado: $KTYPE" ;; esac
    ssh-keygen -l -f "$NODE_PUB" >/dev/null 2>&1 || die "a chave não é válida"
    say "impressão digital: $(ssh-keygen -l -f "$NODE_PUB")"
    if ! { [ -f "$AKR" ] && grep -qF "$KBLOB" "$AKR"; }; then
      [ -f "$AKR" ] && grep -q "permitlisten=\"127.0.0.1:$LOCAL_PORT\"" "$AKR" && die "a porta $LOCAL_PORT já é de outro nó"
      [ -f "$AKR" ] && grep -q " mctest-ia-$NAME\$" "$AKR" && die "já há outra chave para $NAME (use --remover $NAME antes)"
    fi
    FROM=""
    if [ -n "$NODE_IPS" ]; then FROM="from=\"$NODE_IPS\","
    else say "(sem --ip-no: a chave do nó vale vinda de qualquer IP; use se o IP do nó for fixo)"; fi
    LINE="${FROM}restrict,port-forwarding,permitlisten=\"127.0.0.1:$LOCAL_PORT\" $KTYPE $KBLOB mctest-ia-$NAME"
    ak_upsert "$AKR" "$LINE" "$KBLOB" "$REV_USER" "chave do nó (só escuta em 127.0.0.1:$LOCAL_PORT)"
  elif ! { [ -f "$AKR" ] && grep -q " mctest-ia-$NAME\$" "$AKR"; }; then
    die "informe --chave-no (a .pub mostrada por instalar-no-ia.sh no nó)"
  fi
  if [ "$APPLY" -eq 0 ]; then
    plan "esperar o nó conectar, testar e gravar o nó em $ENV_FILE"
    if [ "$RESTART" -eq 1 ]; then restart_django; fi
    exit 0
  fi
  code=000
  say "esperando o nó conectar (até 40 s)..."
  for _ in $(seq 1 20); do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$URL/api/version" || true)
    [ "$code" = 401 ] || [ "$code" = 200 ] && break
    sleep 2
  done
  if [ "$code" != 401 ] && [ "$code" != 200 ]; then
    echo "O nó ainda não conectou em $URL (HTTP $code). No nó, veja:"
    echo "  systemctl status ollama-ia-tunel-mctest; journalctl -u ollama-ia-tunel-mctest -n 20"
    echo "Repita este comando quando ele conectar (a chave já ficou autorizada)."
    exit 1
  fi
  say "o nó conectou"
fi

# ------------------------------------------------------------------ 2. teste e env
echo "== 2. Teste pelo túnel =="
probe "$URL" "$TOKEN_FILE" "$MODEL" || die "teste falhou; o env NÃO foi alterado"
echo "== 3. MCTEST_AI_NODES =="
envtool upsert "$NAME" "$LABEL" "$URL" "$MODEL" "$TOKEN_FILE" "$FIRST"
envtool list
say "apague a cópia do token: shred -u $TOKEN_FILE"
if [ "$RESTART" -eq 1 ]; then
  echo "== 4. Django =="; restart_django
else
  echo "O Django só lê o env ao reiniciar: repita com --reiniciar ou reinicie à mão."
fi
