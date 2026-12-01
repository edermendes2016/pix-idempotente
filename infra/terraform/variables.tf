variable "project" {
  type    = string
  default = "pix-idempotente"
}

variable "region" {
  type    = string
  default = "sa-east-1" # São Paulo
}

variable "domain_name" {
  description = "Domínio público (ex.: pix.seudominio.dev). O certificado ACM precisa existir/validar."
  type        = string
}

variable "acm_certificate_arn" {
  description = "ARN do certificado ACM para o HTTPS do ALB."
  type        = string
}

variable "api_image" {
  description = "Imagem da API no ECR (ex.: 123456789012.dkr.ecr.sa-east-1.amazonaws.com/pix-api:1.0.0)."
  type        = string
}

variable "web_image" {
  type = string
}

variable "alb_ssl_policy" {
  description = "TLS 1.3 + 1.2, com troca de chaves híbrida pós-quântica (X25519MLKEM768) para clientes que suportam."
  type        = string
  default     = "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09"
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}
