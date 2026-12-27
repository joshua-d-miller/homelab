#!/usr/bin/env bash
# How to make the proxy container from an empty Debian one: the installer from community-scripts.org, without Docker.
# Its sites, access lists, certificates and logins come from the nightly backup, between "install" and "start".
# The installer always takes the newest version. That one brings the saved database up to date when it starts.
# Runs as: root, inside the new container. The page starts it. Usage: nginxproxymanager.sh install | start real|test | check
set -euo pipefail
umask 022
export HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin TERM=dumb
SCRIPTS=https://raw.githubusercontent.com/community-scripts

case "$1" in
install)
    # The tools their own builder puts in first.
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo curl mc gnupg2 jq cron logrotate wget xz-utils bzip2 file less nano whiptail python3 perl lsof cpio >/dev/null
    # What their own builder hands to this part. "app" names the update command, which the page uses later.
    export app=nginxproxymanager APPLICATION="Nginx Proxy Manager" DIAGNOSTICS=no VERBOSE=no SSH_ROOT=no PASSWORD="" tz=host
    FUNCTIONS_FILE_PATH="$(curl -fsSL --retry 3 "$SCRIPTS/core/main/lxc/install.func")"
    export FUNCTIONS_FILE_PATH
    installer="$(curl -fsSL --retry 3 "$SCRIPTS/ProxmoxVE/main/install/nginxproxymanager-install.sh")"
    bash -c "$installer" >/root/install.log 2>&1 </dev/null || { tail -c 1500 /root/install.log >&2; exit 1; }
    systemctl stop npm openresty
    rm -f /data/database.sqlite   # the empty one it just made
    ;;
start)
    [ -e /data/database.copy ] || { echo "the backup has no database" >&2; exit 1; }
    mv /data/database.copy /data/database.sqlite
    mkdir -p /data/logs   # not in the backup
    # A copy has the real logins at Let's Encrypt and Cloudflare. Without certbot it can't renew or revoke anything.
    [ "$2" = real ] || { rm -f /usr/local/bin/certbot /opt/certbot/bin/certbot; ln -s /bin/false /usr/local/bin/certbot; }
    systemctl start openresty npm
    ;;
check)
    for _ in $(seq 60); do said="$(curl -s -m 5 http://127.0.0.1:81/api/ || true)"; case "$said" in *'"status":"OK"'*) break ;; esac; sleep 2; done
    case "$said" in *'"status":"OK"'*) ;; *) echo "Nginx Proxy Manager does not answer" >&2; journalctl -u npm -n 5 --no-pager -o cat >&2; exit 1 ;; esac
    /usr/local/openresty/nginx/sbin/nginx -t -q 2>/run/nginx-said || { echo "the web server does not accept the sites" >&2; cat /run/nginx-said >&2; exit 1; }
    python3 -I - <<'PY'
import json, pathlib, socket, sqlite3, ssl, sys
db = sqlite3.connect("file:/data/database.sqlite?mode=ro", uri=True)
sites = [(n, c) for names, c in db.execute("SELECT domain_names, certificate_id FROM proxy_host WHERE is_deleted = 0 AND enabled = 1") for n in json.loads(names)]
if not sites:
    sys.exit("no sites came back")
good, late, bad = [], [], []
for name, certificate in sites:
    if not certificate:
        good.append(name)
        continue
    try:
        with socket.create_connection(("127.0.0.1", 443), 10) as s, ssl.create_default_context().wrap_socket(s, server_hostname=name.replace("*", "any")):
            good.append(name)
    except ssl.SSLCertVerificationError as e:
        (late if e.verify_code == 10 else bad).append(name)
    except OSError:
        bad.append(name)
if bad:
    sys.exit("these sites have no valid certificate of their own: " + ", ".join(bad))
version = pathlib.Path("/root/.nginxproxymanager").read_text().strip()
print(f"Version {version}. {len(good)} of {len(sites)} sites answer with a valid certificate" + (". Expired, to be renewed: " + ", ".join(late) if late else ""))
PY
    ;;
esac
