# Least-privilege policy for the OAuth broker service.
# Grants only the oauth2 plugin endpoints the service calls; no sys/*, auth/*,
# oauth2/config, or oauth2/self/* access.

path "oauth2/servers" {
  capabilities = ["list"]
}

path "oauth2/servers/*" {
  capabilities = ["create", "update", "read", "delete"]
}

path "oauth2/auth-code-url" {
  capabilities = ["create", "update"]
}

path "oauth2/creds/*" {
  capabilities = ["create", "update", "read", "delete"]
}
