# -----------------------------------------------------------------------------
# Outputs after terraform apply
# -----------------------------------------------------------------------------

output "public_ip" {
  description = "Public IP of the EC2 instance"
  value       = aws_instance.app.public_ip
}

output "app_url" {
  description = "URL to open the app in the browser"
  value       = "http://${aws_instance.app.public_ip}:8000"
}

output "ssh_command" {
  description = "SSH command to connect to the instance"
  value       = "ssh -i <your-key.pem> ubuntu@${aws_instance.app.public_ip}"
}

output "instance_id" {
  description = "EC2 instance ID"
  value       = aws_instance.app.id
}

output "rds_endpoint" {
  description = "RDS endpoint (null when use_rds=false)"
  value       = var.use_rds ? aws_db_instance.rds[0].address : null
}

output "rds_port" {
  description = "RDS port (null when use_rds=false)"
  value       = var.use_rds ? aws_db_instance.rds[0].port : null
}

output "rds_db_name" {
  description = "RDS database name (null when use_rds=false)"
  value       = var.use_rds ? var.rds_db_name : null
}
