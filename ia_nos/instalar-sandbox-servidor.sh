#!/usr/bin/env bash
# =============================================================================
# instalar-sandbox-servidor.sh: configura o SANDBOX que roda o código [[def:]]
# das prévias e testes da página "Editar questão" (5.4) e, principalmente, o
# código proposto pela IA (nós de GPU externos), e o do Criar-Variações e do PDF
# da questão (worker persistente, mesmo isolamento). Execute NO SERVIDOR MCTEST,
# como root. Por padrão é dry-run e não altera nada.
#
# Sem este passo, o código proposto pela IA NÃO é executado (a página avisa) e o
# código do professor continua no caminho antigo (fork do Django, como root).
# Com ele, cada prévia/teste roda num processo novo (topic/sandbox_runner.py):
#   - sem rede (unshare --net), como o usuário mctest-sbx (setpriv, sem
#     grupos, no_new_privs, sem capabilities);
#   - limites de memória, CPU, processos e tamanho de arquivo (prlimit);
#   - ambiente vazio: nenhuma senha/token do _settings.env chega ao código.
#
# O script:
#   1. cria o usuário de sistema mctest-sbx (sem shell, sem home, sem senha);
#   2. tmp/ do projeto: grupo mctest-sbx, g+w, setgid e sticky (o sandbox cria
#      figuras e regrava as do grupo, mas não apaga arquivos de outros donos);
#      os arquivos que já estão em tmp/ passam ao grupo mctest-sbx com g+w;
#   3. tira a leitura de "outros" do _settings.env (root e o dono continuam lendo);
#   4. confere que o mctest-sbx lê o Python/venv e o projeto, mas NÃO o _settings.env;
#   5. autoteste pelo mesmo caminho do site (manage.py shell): o código de teste
#      precisa rodar como mctest-sbx, sem rede e sem as variáveis do env.
#
# Uso:
#   sudo bash ia_nos/instalar-sandbox-servidor.sh            # dry-run
#   sudo bash ia_nos/instalar-sandbox-servidor.sh --apply
#   sudo bash ia_nos/instalar-sandbox-servidor.sh --testar   # só o autoteste
# Opções: --projeto /home/operador/PycharmProjects/mctest
#         --venv /home/operador/PycharmProjects/AmbientePython3
#         --env  /home/operador/PycharmProjects/_settings.env
#         --usuario mctest-sbx   (se mudar, defina MCTEST_SANDBOX_USER no env)
# =============================================================================
set -euo pipefail

APPLY=0; ONLY_TEST=0
PROJ=/home/operador/PycharmProjects/mctest
VENV=/home/operador/PycharmProjects/AmbientePython3
ENV_FILE=/home/operador/PycharmProjects/_settings.env
SBX=mctest-sbx

die() { echo "ERRO: $*" >&2; exit 1; }
say() { echo "  $*"; }
plan() { echo "  + $*"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --projeto) PROJ="${2:?}"; shift 2 ;;
    --venv) VENV="${2:?}"; shift 2 ;;
    --env) ENV_FILE="${2:?}"; shift 2 ;;
    --usuario) SBX="${2:?}"; shift 2 ;;
    --apply) APPLY=1; shift ;;
    --testar) ONLY_TEST=1; shift ;;
    -h|--help) sed -n '2,34p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "opção desconhecida: $1 (veja --help)" ;;
  esac
done
case "$SBX" in ''|*[!a-z0-9_-]*) die "--usuario inválido" ;; esac
[ "$(id -u)" -eq 0 ] || die "execute com sudo (o sandbox só existe com o servidor rodando como root)"
PY="$VENV/bin/python3"
[ -x "$PY" ] || die "não achei $PY (use --venv)"
[ -f "$PROJ/manage.py" ] || die "não achei $PROJ/manage.py (use --projeto)"
[ -f "$PROJ/topic/sandbox_runner.py" ] || die "falta topic/sandbox_runner.py: faça o git pull antes"
[ -f "$ENV_FILE" ] || die "não achei $ENV_FILE (use --env)"
for t in unshare setpriv prlimit; do command -v "$t" >/dev/null || die "falta o comando $t (pacote util-linux)"; done

as_sbx() { setpriv --reuid="$SBX" --regid="$SBX" --clear-groups -- "$@"; }

selftest() {
  echo "== Autoteste (mesmo caminho do site: manage.py shell) =="
  local t; t=$(mktemp /tmp/mctest-sbx-test-XXXXXX.py)
  cat > "$t" <<'PY'
from topic import param_check as P
mode = P.sandbox_mode()
print('  modo do sandbox:', mode)
if mode != 'root':
    raise SystemExit('  FALHOU: o modo deveria ser "root" (usuário do sandbox ou util-linux ausente?)')
code = r'''x [[code:a]]
[[def:
import os, socket, pwd
r = ['uid=' + pwd.getpwuid(os.getuid()).pw_name]
try:
    socket.create_connection(('8.8.8.8', 53), timeout=3); r.append('REDE=ABERTA')
except OSError:
    r.append('rede=bloqueada')
leak = [k for k in os.environ if any(s in k for s in ('PASS', 'SECRET', 'AI_NODES', 'TOKEN', 'DB_'))]
r.append('env_segredos=' + (','.join(leak) or 'nenhum'))
try:
    open('/proc/%d/environ' % os.getppid(), 'rb').read(); r.append('ENV_DO_PAI=LIDO')
except OSError:
    r.append('env_do_pai=negado')
try:
    open(@@ENVFILE@@).read(64); r.append('SETTINGS_ENV=LIDO')
except OSError:
    r.append('settings_env=negado')
try:
    f = 'tmp/.mctest-sbx-selftest.txt'; open(f, 'w').write('ok'); os.remove(f); r.append('tmp=grava')
except OSError as e:
    r.append('TMP=SEM_GRAVAR(%s)' % e.__class__.__name__)
raise Exception('RESULTADO ' + ' '.join(r) + ' FIM')
a = 1
]]'''
import os
code = code.replace('@@ENVFILE@@', repr(os.environ['MCTEST_SELFTEST_ENV']))
def check(label, msg):
    i = msg.find('RESULTADO ')
    if i < 0:
        raise SystemExit('  FALHOU (%s): o código de teste não rodou: %s' % (label, msg[:300]))
    j = msg.find(' FIM', i)
    got = msg[i + 10:j if j > 0 else None].split()
    print('  [%s] %s' % (label, ' '.join(got)))
    bad = [g for g in got if g.split('=')[0].isupper() or not g.startswith(('uid=', 'rede=', 'env_segredos=nenhum', 'env_do_pai=', 'settings_env=', 'tmp='))]
    if not got or not got[0] == 'uid=' + os.environ['MCTEST_SELFTEST_SBX']:
        bad.append(got[0] if got else 'uid?')
    if bad:
        raise SystemExit('  FALHOU (%s): %s' % (label, ' '.join(bad)))

res = P.check_proposal(0, code, [], 'QT', draws=1)
check('prévia/teste 5.4', ' '.join(i['msg'] for i in res['items']))
if not P.SANDBOX_EXAMS:
    raise SystemExit('  FALHOU: MCTEST_SANDBOX_EXAMS=0 no env: o Criar-Variações roda o código fora do sandbox')
check('Criar-Variações', str(P.exam_question(code, [], None)[0]))
print('  ok: o código roda isolado (prévias, testes e Criar-Variações)')
PY
  chmod 644 "$t"
  local rc=0
  ( set +u; set -a; . "$ENV_FILE"; set +a
    cd "$PROJ"
    MCTEST_SELFTEST_ENV="$ENV_FILE" MCTEST_SELFTEST_SBX="${MCTEST_SANDBOX_USER:-$SBX}" \
      "$PY" manage.py shell < "$t" 2>&1 | grep -v '^questionParametric' ) || rc=$?
  rm -f "$t"
  return $rc
}

if [ "$ONLY_TEST" -eq 1 ]; then selftest; exit $?; fi
[ "$APPLY" -eq 1 ] || echo "(dry-run: nada será alterado; acrescente --apply)"

echo "== 1. Usuário $SBX =="
if getent passwd "$SBX" >/dev/null; then say "já existe"
elif [ "$APPLY" -eq 1 ]; then
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SBX"
  say "criado (sem shell, sem home, sem senha)"
else plan "useradd --system --no-create-home --shell /usr/sbin/nologin $SBX"; fi

echo "== 2. $PROJ/tmp =="
TMPD="$PROJ/tmp"
[ -d "$TMPD" ] || die "não achei $TMPD"
say "agora: $(stat -c '%A %U:%G' "$TMPD")"
# Arquivos antigos (figuras de nome fixo gravadas pelo Criar-Variações quando ele
# rodava como root): o sandbox precisa REGRAVÁ-los, senão o savefig falha e a
# questão dá erro no próximo Criar-Variações. Grupo mctest-sbx + g+w; o sticky
# continua impedindo que o sandbox APAGUE arquivos de outros donos.
if getent group "$SBX" >/dev/null; then
  OLD=$(find "$TMPD" -mindepth 1 \( -type f -o -type d \) \( ! -group "$SBX" -o ! -perm -g+w \) 2>/dev/null | wc -l || true)
else   # o grupo ainda não existe (dry-run antes do passo 1): todos mudam
  OLD=$(find "$TMPD" -mindepth 1 \( -type f -o -type d \) 2>/dev/null | wc -l || true)
fi
if [ "$APPLY" -eq 1 ]; then
  chgrp "$SBX" "$TMPD"
  chmod g+rwx,g+s,+t "$TMPD"
  find "$TMPD" -mindepth 1 -type d \( ! -group "$SBX" -o ! -perm -g+w \) -exec chgrp "$SBX" {} + -exec chmod g+rwx,g+s {} +
  find "$TMPD" -mindepth 1 -type f \( ! -group "$SBX" -o ! -perm -g+w \) -exec chgrp "$SBX" {} + -exec chmod g+rw {} +
  say "depois: $(stat -c '%A %U:%G' "$TMPD")  (setgid + sticky: o sandbox não apaga arquivos de outros)"
  say "arquivos/pastas antigos passados ao grupo $SBX com g+w: $OLD"
else
  plan "chgrp $SBX $TMPD; chmod g+rwx,g+s,+t $TMPD"
  plan "$OLD arquivos/pastas dentro de tmp/: chgrp $SBX + g+w (o sandbox regrava figuras de nome fixo)"
fi

echo "== 3. $ENV_FILE =="
say "agora: $(stat -c '%A %U:%G' "$ENV_FILE")"
if [ $(( 0$(stat -c %a "$ENV_FILE") & 07 )) -ne 0 ]; then
  if [ "$APPLY" -eq 1 ]; then chmod o-rwx "$ENV_FILE"; say "depois: $(stat -c '%A' "$ENV_FILE")"
  else plan "chmod o-rwx $ENV_FILE (root e o dono continuam lendo)"; fi
else say "ok: outros usuários não leem"; fi

echo "== 4. O que o $SBX enxerga =="
if ! getent passwd "$SBX" >/dev/null; then
  say "(o usuário ainda não existe: confira de novo depois do --apply)"
  exit 0
fi
ok=1
if as_sbx test -r "$PROJ/topic/sandbox_runner.py" && as_sbx "$PY" -I -c 'import numpy, matplotlib, django, sympy' 2>/dev/null; then
  say "lê o projeto e importa numpy/matplotlib/sympy/django: ok"
else
  ok=0
  echo "  ERRO: o $SBX não lê o projeto ou o venv. Pastas no caminho sem permissão de travessia (x) para outros:" >&2
  d="$PROJ"; while [ "$d" != / ]; do
    p=$(stat -c %a "$d"); [ $(( 0$p & 01 )) -eq 0 ] && echo "    $d ($p): chmod o+x $d" >&2; d=$(dirname "$d"); done
  d="$VENV"; while [ "$d" != / ]; do
    p=$(stat -c %a "$d"); [ $(( 0$p & 01 )) -eq 0 ] && echo "    $d ($p): chmod o+x $d" >&2; d=$(dirname "$d"); done
  echo "  (o+x só permite atravessar a pasta, não listar.) Depois rode --testar." >&2
fi
if as_sbx test -r "$ENV_FILE"; then ok=0; echo "  ERRO: o $SBX consegue ler $ENV_FILE" >&2
else say "não lê $ENV_FILE: ok"; fi
if as_sbx test -w "$TMPD"; then say "grava em tmp/: ok"
else
  [ "$APPLY" -eq 1 ] && ok=0
  say "ainda não grava em tmp/ (passo 2)"
fi
[ "$ok" -eq 1 ] || die "corrija os itens acima e rode --testar"
[ "$APPLY" -eq 1 ] || { echo "Dry-run: repita com --apply."; exit 0; }
selftest
echo "Pronto. Se o git pull trouxe código novo (topic/param_check.py, sandbox_runner.py, exam/UtilsLatex.py), reinicie o Django; senão o sandbox já vale na próxima prévia/teste."
