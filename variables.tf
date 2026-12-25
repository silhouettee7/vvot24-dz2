variable "cloud_id" { type = string }
variable "folder_id" { type = string }
variable "prefix" {
  default = "vvot24"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.prefix))
    error_message = "Префикс: 2–20 символов, начиная с латинской буквы."
  }
}
