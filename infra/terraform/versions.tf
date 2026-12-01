# ESBOÇO de infraestrutura para estudo. `terraform apply` cria recursos PAGOS
# (NAT-less, mas RDS, ElastiCache, ALB e VPC endpoints custam por hora).
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # backend "s3" { bucket = "seu-bucket-de-state" key = "pix/terraform.tfstate" region = "sa-east-1" use_lockfile = true }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = var.project, ManagedBy = "terraform" }
  }
}
