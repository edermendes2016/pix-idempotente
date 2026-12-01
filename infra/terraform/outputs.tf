output "alb_dns_name" {
  description = "Aponte um CNAME do seu domínio para cá."
  value       = aws_lb.this.dns_name
}

output "ecs_exec_example" {
  description = "Abrir um shell num container SEM SSH (precisa do Session Manager plugin)."
  value       = "aws ecs execute-command --cluster ${aws_ecs_cluster.this.name} --task <TASK_ID> --container api --interactive --command /bin/sh"
}

output "audit_signing_key_arn" {
  value = aws_kms_key.audit_signing.arn
}
