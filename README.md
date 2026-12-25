# Генератор конспектов лекций

## Развёртывание (Ubuntu 24.04 x86-64 или WSL2, Bash)

1. Docker не нужен: приложение запускается в Cloud Functions.

2. Установить инструменты (если не установлены):

```bash
sudo apt update
sudo apt install -y curl python3 python3-venv ca-certificates
```

3. Задать переменные в terraform.tfvars и применить терраформ

```bash
export YC_TOKEN="$(yc iam create-token)"
terraform init
terraform validate
terraform plan
terraform apply
```

4. Удалить ресурсы

```bash
export YC_TOKEN="$(yc iam create-token)"
terraform destroy
```

## Сервисы Yandex Cloud

API Gateway - HTTPS; Cloud Functions и триггеры - обработчики и таймер; Message Queue - общая очередь; Object Storage - закрытое хранилище; SpeechKit - распознавание; AI Studio (YandexGPT) - конспект; IAM и Resource Manager - сервисный аккаунт, ключ и роли в каталоге. Внешний источник - только API Яндекс Диска и выданный им адрес скачивания.

## Локальные тесты без облака

```bash
python3 -m venv .venv
.venv/bin/pip install -r app/requirements.txt
.venv/bin/python -m unittest -v
```