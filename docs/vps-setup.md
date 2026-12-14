# Setting up a VPS from scratch

A checklist for a small, safe Linux server (Ubuntu 24.04 or Debian 12), written for
running `schiffts-api` (see [deploy.md](deploy.md) for that part). It is the same for
any small service. Time needed: 20–30 minutes.

## 1. Order the server

- **Size:** 1 vCPU and 1–2 GB RAM is enough. About €4–6 a month at Hetzner, Infomaniak,
  Exoscale and similar providers. Pick a location near you (Switzerland or Germany).
- **Image:** Ubuntu 24.04 LTS (security updates until 2029).
- **SSH key:** add your public key in the order form (`cat ~/.ssh/id_ed25519.pub`).
  If you have none: `ssh-keygen -t ed25519`. Choose a key, not a root password.
- **IPv4:** keep it. Some home networks and ESP boards have no IPv6.
- Write down the server's IP address.

## 2. First login and a normal user

Providers create `root` with your key. Work as a normal user from now on.

```sh
ssh root@SERVER_IP

adduser dev                      # choose a password; it is only used for sudo
usermod -aG sudo dev
mkdir -p /home/dev/.ssh
cp /root/.ssh/authorized_keys /home/dev/.ssh/authorized_keys
chown -R dev:dev /home/dev/.ssh && chmod 700 /home/dev/.ssh && chmod 600 /home/dev/.ssh/authorized_keys
```

Open a **second terminal** and check that `ssh dev@SERVER_IP` works and `sudo -v` accepts
the password. Do not close the root session before that.

Add a short name in `~/.ssh/config` on your machine:

```
Host myvps
    HostName SERVER_IP
    User dev
```

## 3. Lock down SSH

Only after step 2 works. Keep one session open while you test.

```sh
sudo tee /etc/ssh/sshd_config.d/10-hardening.conf <<'CONF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
CONF
sudo sshd -t && sudo systemctl reload ssh
```

Test with a new terminal: `ssh myvps` must work, and `ssh root@SERVER_IP` must be refused.
If you lock yourself out, use the provider's web console to fix the file.

## 4. Firewall

```sh
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp            # web: certificate and redirect
sudo ufw allow 443/tcp           # web: HTTPS
sudo ufw --force enable
sudo ufw status
```

Allow SSH **before** enabling the firewall. The provider may also have a network firewall
in its console; use it in the same way (22, 80 and 443 only).

## 5. Updates

```sh
sudo apt-get update && sudo apt-get -y upgrade
sudo apt-get install -y unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades     # answer Yes
```

Security updates then install by themselves. A new kernel needs a reboot now and then:
`ls /var/run/reboot-required` says when (`sudo reboot`, back in a minute).
Also check the timezone only if you read local times in logs: `timedatectl`
(the services here use UTC internally and show Zurich time themselves).

Optional: `sudo apt-get install -y fail2ban` blocks hosts that guess SSH logins.
With password logins off it only reduces log noise.

## 6. A hostname for HTTPS

HTTPS certificates need a name, not an IP address.

1. Own a domain, or use a free dynamic-DNS name.
2. Create an **A record** (and an AAAA record if the server has IPv6), for example
   `rain.example.ch → SERVER_IP`, with a short TTL such as 300 s.
3. Check from your machine: `dig +short rain.example.ch` shows the IP.
   DNS can take a few minutes. Caddy needs it to resolve before it can get a certificate.

## 7. Backups

`schiffts-api` keeps no data: the code is in git and the token is the only secret.
Keep the token in your password manager. If you run something with data, turn on the
provider's snapshots (about 20 % of the server price) and test a restore once.

## 8. Check list

- [ ] `ssh myvps` works with the key; root and password logins are refused
- [ ] `sudo ufw status` shows only 22, 80 and 443
- [ ] `sudo apt-get update && sudo apt-get -y upgrade` shows nothing pending, unattended upgrades are on
- [ ] `dig +short your.hostname` returns the server's IP
- [ ] The token or any other secret is in your password manager, not only on the server

Then continue with [deploy.md](deploy.md), step "Setup".

## If something goes wrong

| Symptom | What to do |
|---|---|
| Locked out of SSH | Provider's web console (VNC) → log in as `dev` with its password → fix `/etc/ssh/sshd_config.d/` |
| `Permission denied (publickey)` | Wrong key or permissions: `~/.ssh` must be 700 and `authorized_keys` 600, owned by the user |
| Site unreachable on 443 | `sudo ufw status`, the provider's firewall, and `sudo systemctl status caddy` |
| Certificate not issued | DNS does not point at the server yet, or port 80 is blocked; `journalctl -u caddy` |
| Server slow or killed processes | `free -m`, `journalctl -k | grep -i oom`: the service is out of memory (lower `hours`) |
