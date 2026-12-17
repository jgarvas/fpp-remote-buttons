# Tailscale package source (used only if the owner clicks "Install Tailscale")

`tailscale-archive-keyring.gpg` is Tailscale's public package-signing key, as published at
https://pkgs.tailscale.com/stable/debian/<codename>.noarmor.gpg:

    pub   rsa4096 2020-02-25 [SC]
          2596A99EAAB33821893C0A79458CA832957F5868
    uid   Tailscale Inc. (Package repository signing key) <info@tailscale.com>

`scripts/apply.sh` installs it as `/etc/apt/keyrings/fpp-remote-buttons-tailscale.gpg`, adds
`/etc/apt/sources.list.d/fpp-remote-buttons-tailscale.list` (signed-by that key) and
`/etc/apt/preferences.d/fpp-remote-buttons-tailscale`, which lets the source supply the
`tailscale` package and nothing else. `scripts/fpp_uninstall.sh` removes all three, and the
package, only when the plugin installed it.
