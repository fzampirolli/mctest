#!/bin/bash

# Verificar se o Django (manage.py runserver) está em execução.
# Não usar "pgrep -x python3": qualquer outro serviço Python na máquina (ex.: o
# tutor em /opt/tutor-cs2, ou um worker do sandbox) fazia o watchdog achar que o
# Django estava no ar e ele nunca mais era reiniciado.
if pgrep -f "manage.py runserver" > /dev/null; then
    echo "O Django (manage.py runserver) está em execução. Não iniciando um novo processo."
else
    echo "O Django não está em execução. Iniciando um novo processo."
    . /home/operador/PycharmProjects/crontabDjango.sh
fi

exit 1

# Verificar se a API Go está rodando na porta 8080
if sudo lsof -i :8080 | grep LISTEN > /dev/null; then
    echo "A API Go já está em execução na porta 8080."
else
    echo "A API Go não está em execução. Iniciando a API Go na porta 8080."

    # Salvar o diretório atual
    CURRENT_DIR=$(pwd)

    # Navegar para o diretório do mctest-validator-api
    cd /home/operador/PycharmProjects/mctest/mctest-validator-api || exit

    # Executar o main.go e redirecionar a saída para logfile.txt
    go run main.go > logfile.txt 2>&1 &

    # Voltar ao diretório original
    cd "$CURRENT_DIR"
fi
