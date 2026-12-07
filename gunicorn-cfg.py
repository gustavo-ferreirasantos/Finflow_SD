# -*- encoding: utf-8 -*-
# Porta 8000: casa com NG_TPL_WEB_HOST=web:8000 do docker-compose.yml (o original usava 5005)

bind = '0.0.0.0:8000'
workers = 2
accesslog = '-'
loglevel = 'info'
capture_output = True
enable_stdio_inheritance = True
