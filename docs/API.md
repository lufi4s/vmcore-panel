# API

Create a token under **Account** and send `Authorization: Bearer vmc_...`. Bodies are JSON. A token has the same
rights as its user. Password changes, token creation, admin-account changes and the console need a password login.

| Method and path | Who | Body |
|---|---|---|
| GET `/api/vms`, `/api/vms/{id}` | own / admin | |
| POST `/api/vms` | any | `image, plan_id, name, password?, ssh_key?` (admin: `user_id, node_id, subnet_id, subnet6_id`) |
| POST `/api/vms/{id}/action` | owner | `action`: start, shutdown, reboot, stop |
| POST `/api/vms/{id}/rebuild` | owner | `image, password?, ssh_key?` |
| POST `/api/vms/{id}/password` | owner | `password?` |
| GET/PUT `/api/vms/{id}/firewall` | owner | `default_in, rules[{action, proto, ports, source}]` |
| GET `/api/vms/{id}/live` | owner | |
| GET/POST `/api/vms/{id}/snapshots`; POST `.../{name}/revert`; DELETE `.../{name}` | owner | `name?` |
| GET/POST `/api/vms/{id}/backups`; POST `.../{name}/restore`; DELETE `.../{name}` | owner | `name?` |
| POST `/api/vms/{id}/suspend`, `/resize`, `/verify`; DELETE `/api/vms/{id}` | admin | `suspend`; `plan_id, reboot` |
| `/api/users`, `/api/plans`, `/api/subnets`, `/api/nodes`, `/api/images`, `/api/audit`, `/api/dashboard` | admin | |
