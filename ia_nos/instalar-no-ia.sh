#!/usr/bin/env bash
# =============================================================================
# instalar-no-ia.sh: prepara um NÓ DE GPU (máquina com Ollama) para atender o
# assistente de IA de "Editar questão" (5.4) do MCTest.
#
# Execute NA MÁQUINA DO NÓ, como root. Por padrão é dry-run e não altera nada.
# O par deste script é incluir-no-ia-servidor.sh, que roda no servidor MCTest.
#
#   MCTest 127.0.0.1:<porta> ══ túnel ssh ══► nó: proxy :11500 (token) ─► Ollama :11434
#
# O proxy exige um token e só deixa passar chat, geração, lista de modelos e
# /api/ps. /api/pull, /api/delete e /api/create ficam bloqueados para quem vem
# pelo túnel. O token é gerado no --apply, gravado em
# /root/ollama-node-token-<nome>.txt (600) e nunca aparece na tela. Se o nó já
# tem o proxy (ex.: guiou-Dell), o token existente é mantido.
#
# Há dois modos de túnel. Escolha conforme quem consegue alcançar quem:
#   direto  (padrão) o MCTEST abre ssh até o nó. O nó precisa da porta 22
#           acessível a partir do MCTest. Aqui se cria o usuário ollama-tunnel,
#           que só pode abrir 127.0.0.1:11500 (permitopen).
#   reverso o NÓ abre ssh até o MCTest (nó atrás de NAT/firewall, ex.: Titan).
#           Aqui se cria a chave do nó e o serviço ollama-ia-tunel-mctest
#           (ssh -R). No servidor, o usuário ollama-node só pode escutar em
#           127.0.0.1:<porta> (permitlisten).
#
# Passos, modo direto:
#   1. no nó:      sudo bash instalar-no-ia.sh --nome lab2 --apply
#   2. no MCTest:  sudo bash incluir-no-ia-servidor.sh --nome lab2 --host <ip> ...
#                  (gera a chave do MCTest e mostra a .pub)
#   3. no nó:      sudo bash instalar-no-ia.sh --nome lab2 --chave-servidor mctest-lab2.pub \
#                     --ip-servidor <IP do MCTest> --apply
#   4. copie /root/ollama-node-token-lab2.txt para o MCTest (scp) e repita o passo 2
#
# Passos, modo reverso:
#   1. no nó:      sudo bash instalar-no-ia.sh --nome titan --modo reverso \
#                     --servidor mctest.ufabc.edu.br --porta-servidor 11451 --apply
#                  (gera a chave do nó e mostra a .pub)
#   2. no MCTest:  sudo bash incluir-no-ia-servidor.sh --nome titan --modo reverso \
#                     --porta 11451 --chave-no titan.pub --token-file ... --apply
#
# Opções:
#   --nome N             identificador do nó (minúsculas, números, - ou _)
#   --modelo M           modelo a conferir no Ollama (padrão gemma4:12b)
#   --baixar-modelo      faz "ollama pull" do modelo se ele faltar
#   --ollama-port 11434  --proxy-port 11500
#   --chave-servidor F   (direto) autoriza a chave pública do MCTest
#   --ip-servidor IPs    (direto) só aceita a chave vindo destes IPs (from="..."): o IP
#                        do MCTest como este nó o vê. Recomendado; vírgulas para vários.
#   --modo direto|reverso
#   --servidor HOST      (reverso) endereço ssh do MCTest
#   --porta-servidor P   (reverso) porta em 127.0.0.1 no MCTest (11436–11499)
#   --usuario-servidor U (reverso) padrão ollama-node
#   --known-hosts F      (reverso) known_hosts com a chave do MCTest. Sem ele,
#                        o script faz ssh-keyscan e pede confirmação da impressão digital.
#   --apply              aplica; sem ele, só mostra o que faria
# =============================================================================
set -euo pipefail

APPLY=0
NAME=""
MODEL="gemma4:12b"
PULL=0
OLLAMA_PORT=11434
PROXY_PORT=11500
MODE=direto
SERVER_KEY=""
SERVER_IPS=""
SERVER_HOST=""
SERVER_PORT=""
SERVER_USER=ollama-node
KNOWN_HOSTS_SRC=""
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)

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
    --modelo) MODEL="${2:?}"; shift 2 ;;
    --baixar-modelo) PULL=1; shift ;;
    --ollama-port) OLLAMA_PORT="${2:?}"; shift 2 ;;
    --proxy-port) PROXY_PORT="${2:?}"; shift 2 ;;
    --chave-servidor) SERVER_KEY="${2:?}"; shift 2 ;;
    --ip-servidor) SERVER_IPS="${2:?}"; shift 2 ;;
    --modo) MODE="${2:?}"; shift 2 ;;
    --servidor) SERVER_HOST="${2:?}"; shift 2 ;;
    --porta-servidor) SERVER_PORT="${2:?}"; shift 2 ;;
    --usuario-servidor) SERVER_USER="${2:?}"; shift 2 ;;
    --known-hosts) KNOWN_HOSTS_SRC="${2:?}"; shift 2 ;;
    --apply) APPLY=1; shift ;;
    -h|--help) sed -n '2,52p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "opção desconhecida: $1 (veja --help)" ;;
  esac
done
case "$NAME" in ''|*[!a-z0-9_-]*) die "informe --nome com letras minúsculas, números, - ou _" ;; esac
case "$OLLAMA_PORT$PROXY_PORT" in *[!0-9]*) die "portas inválidas" ;; esac
case "$MODE" in direto|reverso) ;; *) die "--modo deve ser direto ou reverso" ;; esac
[ -z "$SERVER_IPS" ] || valid_ips "$SERVER_IPS"
case "$MODEL" in ''|*[!A-Za-z0-9._:/-]*) die "--modelo inválido" ;; esac
if [ "$MODE" = reverso ]; then
  case "$SERVER_HOST" in ''|*[!A-Za-z0-9.:-]*) die "--servidor obrigatório no modo reverso" ;; esac
  case "$SERVER_PORT" in ''|*[!0-9]*) die "--porta-servidor obrigatória no modo reverso" ;; esac
  [ "$SERVER_PORT" -ge 11436 ] && [ "$SERVER_PORT" -le 11499 ] || die "--porta-servidor fora de 11436–11499"
  case "$SERVER_USER" in ''|*[!a-z0-9_-]*) die "--usuario-servidor inválido" ;; esac
  [ -z "$SERVER_KEY" ] || die "--chave-servidor é do modo direto"
fi
[ -f "$SCRIPT_DIR/proxy_ollama_vision.py" ] || die "falta $SCRIPT_DIR/proxy_ollama_vision.py (copie a pasta ia_nos inteira)"

if [ "$APPLY" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "--apply exige root (sudo)"
else
  echo "(dry-run: nada será alterado; acrescente --apply)"
fi

PROXY_ENV=/etc/ollama-node-proxy/env
TOKEN_OUT="/root/ollama-node-token-$NAME.txt"
PROXY_UNIT=/etc/systemd/system/ollama-node-proxy.service
TUN_USER=ollama-tunnel              # direto: quem o MCTest usa para entrar aqui
TUN_HOME=/var/lib/ollama-tunnel
AK="$TUN_HOME/.ssh/authorized_keys"
REV_CONF=/etc/ollama-ia-tunel       # reverso: chave e known_hosts deste nó
REV_KEY="$REV_CONF/tunel_ed25519"
REV_UNIT=/etc/systemd/system/ollama-ia-tunel-mctest.service

# ---------------------------------------------------------------- 1. Ollama
echo "== 1. Ollama em 127.0.0.1:$OLLAMA_PORT =="
TAGS=$(curl -fsS --max-time 5 "http://127.0.0.1:$OLLAMA_PORT/api/tags" 2>/dev/null || true)
if [ -z "$TAGS" ]; then
  die "o Ollama não respondeu em 127.0.0.1:$OLLAMA_PORT (instale: curl -fsSL https://ollama.com/install.sh | sh)"
fi
say "Ollama respondeu"
if ss -tlnH "sport = :$OLLAMA_PORT" 2>/dev/null | awk '{print $4}' | grep -qvE '^(127\.0\.0\.1|\[::1\]):'; then
  echo "  PERIGO: o Ollama escuta fora do 127.0.0.1 ($(ss -tlnH "sport = :$OLLAMA_PORT" | awk '{print $4}' | tr '\n' ' '))." >&2
  echo "  Qualquer máquina da rede contornaria o proxy e o token. Tire OLLAMA_HOST=0.0.0.0 do serviço:" >&2
  echo "    sudo systemctl edit ollama   (remova Environment=OLLAMA_HOST=...); sudo systemctl restart ollama" >&2
  [ "$APPLY" -eq 1 ] && die "corrija o OLLAMA_HOST antes do --apply"
fi
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | sed 's/^/  GPU: /' || true
  say "(use o nome e a memória da GPU do Ollama em --label no servidor, ex.: \"RTX 2000 Ada 16 GB\")"
fi
if printf '%s' "$TAGS" | python3 -c 'import json,sys; m=sys.argv[1]; m=m if ":" in m else m+":latest"; sys.exit(0 if any(x.get("name")==m for x in json.load(sys.stdin).get("models",[])) else 1)' "$MODEL"; then
  say "modelo $MODEL presente"
elif [ "$PULL" -eq 1 ]; then
  if [ "$APPLY" -eq 1 ]; then ollama pull "$MODEL"; else plan "ollama pull $MODEL"; fi
else
  echo "  AVISO: o modelo $MODEL não está no Ollama; use --baixar-modelo ou ollama pull $MODEL" >&2
fi

# ---------------------------------------------------------------- 2. proxy com token
echo "== 2. Proxy com token: 127.0.0.1:$PROXY_PORT -> Ollama 127.0.0.1:$OLLAMA_PORT =="
EXISTING_TOKEN=0
if [ -r "$PROXY_ENV" ] && grep -q '^PROXY_TOKEN=.' "$PROXY_ENV"; then
  EXISTING_TOKEN=1; say "proxy já configurado: o token atual será mantido"
fi
if [ "$APPLY" -eq 0 ]; then
  plan "usuário de sistema ollama-node-proxy (sem shell)"
  plan "/opt/ollama-node-proxy/proxy_ollama_vision.py"
  plan "$PROXY_ENV (640) com PROXY_TOKEN=$([ $EXISTING_TOKEN -eq 1 ] && echo '<atual>' || echo '<novo>') e EXTRA_PATHS=/api/ps"
  plan "token em $TOKEN_OUT (600)"
  plan "$PROXY_UNIT (systemd endurecido), habilitar e iniciar"
else
  getent passwd ollama-node-proxy >/dev/null || \
    useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin ollama-node-proxy
  install -d -m 755 -o root -g root /opt/ollama-node-proxy
  install -m 644 -o root -g root "$SCRIPT_DIR/proxy_ollama_vision.py" /opt/ollama-node-proxy/proxy_ollama_vision.py
  install -d -m 750 -o root -g ollama-node-proxy /etc/ollama-node-proxy
  NODE_TOKEN=$(sed -n 's/^PROXY_TOKEN=//p' "$PROXY_ENV" 2>/dev/null | tail -1 || true)
  [ -n "$NODE_TOKEN" ] || NODE_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
  EXTRA=$(sed -n 's/^EXTRA_PATHS=//p' "$PROXY_ENV" 2>/dev/null | tail -1 || true)
  case ",$EXTRA," in *,/api/ps,*) ;; *) EXTRA="${EXTRA:+$EXTRA,}/api/ps" ;; esac
  [ -f "$PROXY_ENV" ] && cp -p "$PROXY_ENV" "$PROXY_ENV.bak-$(date +%Y%m%d%H%M%S)"
  ( umask 077
    printf 'UPSTREAM=http://127.0.0.1:%s\nBIND=127.0.0.1\nPORT=%s\nPROXY_TOKEN=%s\nEXTRA_PATHS=%s\nTIMEOUT=300\nMAX_BODY=1048576\n' \
      "$OLLAMA_PORT" "$PROXY_PORT" "$NODE_TOKEN" "$EXTRA" > "$PROXY_ENV"
    printf '%s\n' "$NODE_TOKEN" > "$TOKEN_OUT" )
  chown root:ollama-node-proxy "$PROXY_ENV"; chmod 640 "$PROXY_ENV"; chmod 600 "$TOKEN_OUT"
  unset NODE_TOKEN
  printf '[Unit]\nDescription=Proxy do nó de IA %s (token na frente do Ollama)\nAfter=network-online.target ollama.service\n\n[Service]\nUser=ollama-node-proxy\nGroup=ollama-node-proxy\nEnvironmentFile=%s\nExecStart=/usr/bin/python3 /opt/ollama-node-proxy/proxy_ollama_vision.py\nRestart=always\nRestartSec=3\nNoNewPrivileges=true\nPrivateTmp=true\nProtectSystem=strict\nProtectHome=true\nProtectKernelTunables=true\nProtectControlGroups=true\nProtectKernelModules=true\nLockPersonality=true\nRestrictAddressFamilies=AF_INET AF_INET6\n\n[Install]\nWantedBy=multi-user.target\n' \
    "$NAME" "$PROXY_ENV" > "$PROXY_UNIT"
  chmod 644 "$PROXY_UNIT"
  systemctl daemon-reload
  systemctl enable ollama-node-proxy >/dev/null
  systemctl restart ollama-node-proxy
  code=000
  for _ in 1 2 3 4 5; do
    sleep 1
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:$PROXY_PORT/api/version" || true)
    [ "$code" != 000 ] && break
  done
  [ "$code" = 401 ] || die "o proxy respondeu $code sem token (esperado 401); veja journalctl -u ollama-node-proxy -n 30"
  say "proxy no ar: sem token responde 401"
  say "token em $TOKEN_OUT (não exibido)"
fi

# ---------------------------------------------------------------- 3. túnel
if [ "$MODE" = direto ]; then
  echo "== 3. Acesso do MCTest (modo direto): usuário $TUN_USER, só 127.0.0.1:$PROXY_PORT =="
  if ! getent passwd "$TUN_USER" >/dev/null; then
    if [ "$APPLY" -eq 1 ]; then
      useradd --system --create-home --home-dir "$TUN_HOME" --shell /usr/sbin/nologin "$TUN_USER"
    else plan "usuário de sistema $TUN_USER (sem shell, sem senha, home $TUN_HOME)"; fi
  fi
  if [ "$APPLY" -eq 1 ]; then
    TUN_HOME=$(getent passwd "$TUN_USER" | cut -d: -f6); AK="$TUN_HOME/.ssh/authorized_keys"
    install -d -m 700 -o "$TUN_USER" -g "$TUN_USER" "$TUN_HOME/.ssh"
    [ -f "$AK" ] || install -m 600 -o "$TUN_USER" -g "$TUN_USER" /dev/null "$AK"
  fi
  if sshd -T 2>/dev/null | grep -qiE '^(allowusers|allowgroups) '; then
    echo "  AVISO: o sshd tem AllowUsers/AllowGroups; inclua $TUN_USER:" >&2
    sshd -T 2>/dev/null | grep -iE '^(allowusers|allowgroups) ' >&2
  fi
  sshd_lock "$TUN_USER" local
  if [ -z "$SERVER_KEY" ]; then
    say "chave do MCTest ainda não informada. Ela é gerada por incluir-no-ia-servidor.sh;"
    say "depois rode este script de novo com --chave-servidor <arquivo.pub> --apply"
  else
    [ -f "$SERVER_KEY" ] || die "chave não encontrada: $SERVER_KEY"
    [ "$(grep -cvE '^\s*(#|$)' "$SERVER_KEY")" -eq 1 ] || die "o arquivo deve ter exatamente uma chave"
    read -r KTYPE KBLOB _ < <(grep -vE '^\s*(#|$)' "$SERVER_KEY")
    case "$KTYPE" in ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) ;; *) die "tipo de chave inesperado: $KTYPE (use só a .pub)" ;; esac
    ssh-keygen -l -f "$SERVER_KEY" >/dev/null 2>&1 || die "a chave não é válida"
    say "impressão digital: $(ssh-keygen -l -f "$SERVER_KEY")"
    FROM=""
    if [ -n "$SERVER_IPS" ]; then FROM="from=\"$SERVER_IPS\","
    else echo "  AVISO: sem --ip-servidor, a chave vale vinda de qualquer IP. Recomendado: --ip-servidor <IP do MCTest>" >&2; fi
    LINE="${FROM}restrict,port-forwarding,permitopen=\"127.0.0.1:$PROXY_PORT\" $KTYPE $KBLOB mctest-ia-$NAME"
    ak_upsert "$AK" "$LINE" "$KBLOB" "$TUN_USER" "chave do MCTest (só abre 127.0.0.1:$PROXY_PORT)"
  fi
else
  echo "== 3. Túnel reverso: MCTest 127.0.0.1:$SERVER_PORT -> este nó 127.0.0.1:$PROXY_PORT =="
  if ! getent passwd "$TUN_USER" >/dev/null; then
    if [ "$APPLY" -eq 1 ]; then
      useradd --system --create-home --home-dir "$TUN_HOME" --shell /usr/sbin/nologin "$TUN_USER"
    else plan "usuário de sistema $TUN_USER (roda o ssh do túnel)"; fi
  fi
  if [ "$APPLY" -eq 1 ]; then
    install -d -m 750 -o root -g "$TUN_USER" "$REV_CONF"
  else plan "$REV_CONF (750 root:$TUN_USER)"; fi
  # known_hosts do MCTest
  if [ -n "$KNOWN_HOSTS_SRC" ]; then
    [ -f "$KNOWN_HOSTS_SRC" ] || die "known_hosts não encontrado: $KNOWN_HOSTS_SRC"
    say "host key do MCTest:"; ssh-keygen -lf "$KNOWN_HOSTS_SRC" | sed 's/^/    /'
    if [ "$APPLY" -eq 1 ]; then install -m 644 "$KNOWN_HOSTS_SRC" "$REV_CONF/known_hosts"
    else plan "copiar $KNOWN_HOSTS_SRC para $REV_CONF/known_hosts"; fi
  elif [ ! -s "$REV_CONF/known_hosts" ]; then
    SCAN=$(ssh-keyscan -T 5 -t ed25519 "$SERVER_HOST" 2>/dev/null || true)
    if [ -z "$SCAN" ]; then
      [ "$APPLY" -eq 1 ] && die "ssh-keyscan não obteve a chave de $SERVER_HOST:22"
      echo "  AVISO: ssh-keyscan não obteve a chave de $SERVER_HOST:22" >&2
    else
      echo "  host key de $SERVER_HOST obtida por ssh-keyscan:"
      printf '%s\n' "$SCAN" | ssh-keygen -lf - | sed 's/^/    /'
      echo "  Confira NO MCTEST: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"
      if [ "$APPLY" -eq 1 ]; then
        read -r -p "  A impressão digital confere? [s/N] " ok
        case "$ok" in s|S|sim|y|Y) ;; *) die "cancelado: host key não confirmada" ;; esac
        printf '%s\n' "$SCAN" > "$REV_CONF/known_hosts"; chmod 644 "$REV_CONF/known_hosts"
      else plan "gravar a host key em $REV_CONF/known_hosts (pede confirmação)"; fi
    fi
  fi
  if [ ! -f "$REV_KEY" ]; then
    if [ "$APPLY" -eq 1 ]; then
      ssh-keygen -q -t ed25519 -N '' -C "mctest-ia-$NAME" -f "$REV_KEY"
      chown "$TUN_USER:$TUN_USER" "$REV_KEY" "$REV_KEY.pub"; chmod 600 "$REV_KEY"; chmod 644 "$REV_KEY.pub"
    else plan "gerar chave $REV_KEY"; fi
  fi
  UNIT_TEXT="[Unit]
Description=Túnel reverso do nó de IA $NAME até o MCTest ($SERVER_HOST)
After=network-online.target ollama-node-proxy.service
Wants=network-online.target

[Service]
User=$TUN_USER
Group=$TUN_USER
ExecStart=/usr/bin/ssh -N -T -p 22 \\
  -o ExitOnForwardFailure=yes -o BatchMode=yes \\
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \\
  -o StrictHostKeyChecking=yes \\
  -o UserKnownHostsFile=$REV_CONF/known_hosts \\
  -i $REV_KEY \\
  -R 127.0.0.1:$SERVER_PORT:127.0.0.1:$PROXY_PORT \\
  $SERVER_USER@$SERVER_HOST
Restart=always
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadOnlyPaths=$REV_CONF

[Install]
WantedBy=multi-user.target"
  if [ "$APPLY" -eq 1 ]; then
    printf '%s\n' "$UNIT_TEXT" > "$REV_UNIT"; chmod 644 "$REV_UNIT"
    systemctl daemon-reload
    systemctl enable ollama-ia-tunel-mctest >/dev/null
    systemctl restart ollama-ia-tunel-mctest
    say "serviço ollama-ia-tunel-mctest instalado; ele tenta conectar a cada 10 s."
  else
    plan "escrever $REV_UNIT e iniciar:"; printf '%s\n' "$UNIT_TEXT" | sed 's/^/      /'
  fi
fi

# ---------------------------------------------------------------- próximo passo
echo
echo "== Próximo passo, no servidor MCTest =="
if [ "$MODE" = direto ]; then
  IP=$(hostname -I 2>/dev/null | awk '{print $1}')
  echo "  1. copie o token para o MCTest, sem exibir (ex.: scp $TOKEN_OUT operador@mctest:~/)"
  echo "  2. sudo bash ia_nos/incluir-no-ia-servidor.sh --nome $NAME --host ${IP:-<ip do nó>} \\"
  echo "        --label \"<GPU> <memória> GB\" --modelo $MODEL --token-file ~operador/$(basename "$TOKEN_OUT") --apply"
  if [ -z "$SERVER_KEY" ]; then
    echo "  3. traga a .pub que ele mostrar e rode aqui: --chave-servidor <arquivo.pub> --ip-servidor <IP do MCTest> --apply"
  fi
else
  echo "  1. copie para o MCTest a chave pública $REV_KEY.pub e o token $TOKEN_OUT"
  echo "  2. sudo bash ia_nos/incluir-no-ia-servidor.sh --nome $NAME --modo reverso --porta $SERVER_PORT \\"
  echo "        --chave-no $NAME.pub --label \"<GPU> <memória> GB\" --modelo $MODEL \\"
  echo "        --token-file ~operador/$(basename "$TOKEN_OUT") --apply"
  if [ -f "$REV_KEY.pub" ]; then echo; echo "  Chave pública deste nó:"; echo "  $(cat "$REV_KEY.pub")"; fi
fi
