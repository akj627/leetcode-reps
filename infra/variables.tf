variable "owner_email" {
  description = "Your Google account's email: the first invite. Existing progress is assigned to this account."
  type        = string
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "leetcode-reps"
}

variable "timezone" {
  description = "Default time zone for users who haven't picked one (Schedule tab). Decides when their day starts and their reminder fires."
  type        = string
  default     = "America/New_York"
}

variable "reminder_time" {
  description = "Default reminder email and calendar event time, HH:MM, for users who haven't picked one (Schedule tab)."
  type        = string
  default     = "08:00"
}

variable "protect_data" {
  description = "Blocks deleting the DynamoDB table (your progress). scripts/destroy-aws.sh turns it off."
  type        = bool
  default     = true
}

variable "build_dir" {
  description = "Folder scripts/deploy-aws.sh fills with the Lambda code."
  type        = string
  default     = ".build/lambda"
}

variable "google_client_id" {
  description = "From the OAuth client you create in Google Cloud Console (README: Setting up Google sign-in)."
  type        = string
}

variable "google_client_secret" {
  description = "From the same OAuth client. Kept in terraform.tfvars, which git ignores."
  type        = string
  sensitive   = true
}
