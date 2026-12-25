locals {
  name  = var.prefix
  files = fileset("${path.module}/app", "*")
  hash  = sha256(join("", [for file in local.files : filesha256("${path.module}/app/${file}")]))
}
resource "terraform_data" "bundle" {
  triggers_replace = local.hash
  provisioner "local-exec" {
    command = "cd app && python3 -m zipfile -c ../function.zip main.py index.html requirements.txt"
  }
}
resource "yandex_iam_service_account" "app" {
  name = "${local.name}-app"
}
resource "yandex_resourcemanager_folder_iam_member" "roles" {
  for_each  = toset(["storage.editor", "ymq.admin", "functions.functionInvoker", "ai.speechkit-stt.user", "ai.languageModels.user"])
  folder_id = var.folder_id
  role      = each.key
  member    = "serviceAccount:${yandex_iam_service_account.app.id}"
}
resource "yandex_iam_service_account_static_access_key" "key" {
  service_account_id = yandex_iam_service_account.app.id
  depends_on         = [yandex_resourcemanager_folder_iam_member.roles]
}
resource "yandex_storage_bucket" "data" {
  bucket        = "${local.name}-notes-${var.folder_id}"
  access_key    = yandex_iam_service_account_static_access_key.key.access_key
  secret_key    = yandex_iam_service_account_static_access_key.key.secret_key
  force_destroy = true
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
}
resource "yandex_message_queue" "jobs" {
  name                       = "${local.name}-jobs"
  access_key                 = yandex_iam_service_account_static_access_key.key.access_key
  secret_key                 = yandex_iam_service_account_static_access_key.key.secret_key
  visibility_timeout_seconds = 660
}
resource "yandex_function" "app" {
  for_each           = { web = 256, worker = 2048, watchdog = 256 }
  name               = "${local.name}-${each.key}"
  runtime            = "python312"
  entrypoint         = "main.${each.key}"
  memory             = each.value
  execution_timeout  = each.key == "worker" ? 600 : 30
  service_account_id = yandex_iam_service_account.app.id
  user_hash          = local.hash
  environment = sensitive({
    BUCKET        = yandex_storage_bucket.data.bucket
    QUEUE         = yandex_message_queue.jobs.id
    FOLDER        = var.folder_id
    ACCESS_ID     = yandex_iam_service_account_static_access_key.key.access_key
    ACCESS_SECRET = yandex_iam_service_account_static_access_key.key.secret_key
  })
  content { zip_filename = "function.zip" }
  depends_on = [terraform_data.bundle]
}
resource "yandex_function_trigger" "queue" {
  name = "${local.name}-dispatch"
  message_queue {
    queue_id           = yandex_message_queue.jobs.arn
    service_account_id = yandex_iam_service_account.app.id
    batch_size         = 1
    batch_cutoff       = 1
  }
  function {
    id                 = yandex_function.app["worker"].id
    service_account_id = yandex_iam_service_account.app.id
  }
}
resource "yandex_function_trigger" "timer" {
  name = "${local.name}-timer"
  timer { cron_expression = "* * * * ? *" }
  function {
    id                 = yandex_function.app["watchdog"].id
    service_account_id = yandex_iam_service_account.app.id
  }
}
resource "yandex_api_gateway" "web" {
  name = "${local.name}-gateway"
  spec = jsonencode({
    openapi = "3.0.0"
    info    = { title = "${local.name}-notes", version = "1.0" }
    paths = { for path, methods in { "/" = ["get", "post"], "/jobs" = ["get"], "/pdf/{id}" = ["get"] } :
      path => { for method in methods : method => {
        parameters = path == "/pdf/{id}" ? [{ name = "id", in = "path", required = true, schema = { type = "string" } }] : []
        responses  = { default = { description = "Ответ приложения" } }
        "x-yc-apigateway-integration" = {
          type               = "cloud_functions"
          function_id        = yandex_function.app["web"].id
          service_account_id = yandex_iam_service_account.app.id
        }
      } }
    }
  })
}
output "url" { value = "https://${yandex_api_gateway.web.domain}/" }
