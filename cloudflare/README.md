# Cloudflare package source (used only if the owner clicks "Install cloudflared")

`cloudflare-main.gpg` is Cloudflare's public package-signing key, as published at
https://pkg.cloudflare.com/cloudflare-main.gpg:

    pub   rsa4096 2025-10-23 [SC]
          CC94 B39C 77AE 7342 A68B  8962 8A68 2D30 8D4E 5E73
    uid   CloudFlare Software Packaging 2025 <help@cloudflare.com>

`scripts/cloudflared-install.sh` installs it as `/etc/apt/keyrings/fpp-remote-buttons-cloudflare.gpg`,
adds `/etc/apt/sources.list.d/fpp-remote-buttons-cloudflare.list` (signed-by that key, suite `any`)
and `/etc/apt/preferences.d/fpp-remote-buttons-cloudflare`, which lets the source supply the
`cloudflared` package and nothing else. `scripts/fpp_uninstall.sh` removes all three, and the
package, only when the plugin installed it.
