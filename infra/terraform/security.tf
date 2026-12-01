# Nenhum security group abaixo tem regra para a porta 22. Só o ALB aceita tráfego
# da internet, e só em 443.

resource "aws_security_group" "alb" {
  name   = "${var.project}-alb"
  vpc_id = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "alb_to_tasks" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8080
}

resource "aws_security_group" "tasks" {
  name   = "${var.project}-tasks"
  vpc_id = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_alb" {
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "tasks_all_in_vpc" {
  security_group_id = aws_security_group.tasks.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "tasks_s3" {
  security_group_id = aws_security_group.tasks.id
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_security_group" "data" {
  name   = "${var.project}-data"
  vpc_id = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "postgres_from_tasks" {
  security_group_id            = aws_security_group.data.id
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_ingress_rule" "redis_from_tasks" {
  security_group_id            = aws_security_group.data.id
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = 6379
  to_port                      = 6379
}

resource "aws_security_group" "endpoints" {
  name   = "${var.project}-endpoints"
  vpc_id = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "endpoints_https" {
  security_group_id = aws_security_group.endpoints.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# --- Chaves e segredos --------------------------------------------------------

# Chave simétrica (AES-256-GCM) para criptografar RDS, Redis, logs e segredos em repouso.
# AES-256 continua seguro contra computadores quânticos (Grover só reduz a ~128 bits).
resource "aws_kms_key" "data" {
  description         = "${var.project} dados em repouso"
  enable_key_rotation = true
}

# Chave de ASSINATURA pós-quântica (ML-DSA, FIPS 204) para a trilha de auditoria.
# Substitui o HMAC local: qualquer auditor com a chave pública consegue verificar.
resource "aws_kms_key" "audit_signing" {
  description              = "${var.project} assinatura ML-DSA da trilha de auditoria"
  customer_master_key_spec = "ML_DSA_65"
  key_usage                = "SIGN_VERIFY"
}

resource "random_password" "audit_hmac" {
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "app" {
  name       = "${var.project}/app"
  kms_key_id = aws_kms_key.data.arn
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id = aws_secretsmanager_secret.app.id
  secret_string = jsonencode({
    AUDIT_SIGNING_KEY = random_password.audit_hmac.result
  })
}
