# Terraform Configuration for Proxmox and Kubernetes

This directory contains Terraform configuration files for setting up Proxmox VMs and a Kubernetes cluster.

## Directory Structure

- `.gitignore`: Git ignore file for Terraform state and configuration files.
- `.terraform.lock.hcl`: Lock file for Terraform providers.
- `main.tf`: Main Terraform configuration file.
- `providers.tf`: Provider configuration file.
- `terraform.tfstate`: Terraform state file.
- `terraform.tfstate.backup`: Backup of the Terraform state file.
- `terraform.tfvars.example`: Example values. Copy it to `terraform.tfvars` and edit it.
- `variables.tf`: Variables definition file.
- `README.md`: This README file.

## Prerequisites

- [Terraform](https://www.terraform.io/) installed on your local machine.
- Proxmox server with API access.
- SSH access to the Proxmox server.


## Variables

The following variables are defined in `variables.tf`:

- `proxmox_api_token_id` and `proxmox_api_token_secret`: a Proxmox API token (recommended), e.g. `terraform@pve!mytoken`.
- `proxmox_username` and `proxmox_password`: or a user and password instead (e.g., `root@pam`). Set one pair, not both.
- `proxmox_host_ip`: Proxmox host IP address.
- `vm_username`: Username for the VM.
- `vm_password`: Password for the VM.
- `k8s_master_ip`: IP address for the Kubernetes master node.
- `storage_pool_name`: Name of the storage pool in Proxmox.
- `subnet_gw`: Subnet gateway.
- `subnet_mask`: Subnet mask.
- `pve_node_name`: Proxmox node name.
- `k8s_worker_ips`: List of IP addresses for Kubernetes worker nodes.
- `template_name`: Name of the VM template.

## Setup Instructions

1. Ensure that the Proxmox server is accessible and the API is enabled.
2. Copy `files/terraform.tfvars.example` to `files/terraform.tfvars` and customize it. That file is ignored by Git, so your values and secrets stay out of the repo.
3. Initialize Terraform:

    ```sh
    terraform init
    ```

4. Plan the Terraform deployment:

    ```sh
    terraform plan
    ```

5. Apply the Terraform configuration:

    ```sh
    terraform apply
    ```

## Troubleshooting

- Check the status of the Terraform deployment:

    ```sh
    terraform show
    ```

- Verify the state of the resources:

    ```sh
    terraform state list
    ```

- Inspect the details of a specific resource:

    ```sh
    terraform state show <resource_name>
    ```

- If you encounter issues, you can destroy the resources and start over:

    ```sh
    terraform destroy
    ```

## Ignored Files

The following files and directories are ignored by Git as specified in `.gitignore`:

- `terraform.tfvars`: Your real variable values (copy of the `.example` file).
- `.terraform/`: Directory used by Terraform for caching.
- `*.tfstate`: Terraform state files.
- `*.tfstate.backup`: Backup of the Terraform state files.

## License

This project is licensed under the MIT License.