# 💡 **About**

`bypasshub` is an abstraction around a set of tools to bypass internet censorship in extremely restricted regions such as Iran or China.

The goal of the project is to minimize the work needed to configure the required tools, so the end user can get things done quickly. It also tries to follow best practices to honor both security and performance.

# ⚙️ **How It Works**

- **Looks like a normal website.** The server uses a valid certificate for your real domain and serves a regular website. Active probes and most failed logins see only that site.
- **Hidden in common protocols.** Proxy and VPN traffic runs inside TLS (TCP) and QUIC/DTLS (UDP), so it blends in with regular web traffic.
- **One port, many services.** Connections are routed by port and SNI, so every service can share port `443`.

# 📋 **How to Use**

Requires [`Docker`](https://docs.docker.com/engine/install/) to be installed.

```sh
git clone https://github.com/Soberia/bypasshub.git
cd bypasshub
```

Edit `.env` file to set [`DOMAIN`](#DOMAIN) and [`PUBLIC_IPV4`](#PUBLIC_IPV4) and **change every `*_SNI` value** to something unique (e.g. `my.$DOMAIN` to `hotdog.$DOMAIN`).

Choose one DNS setup:

- **Built-in DNS server**: enable [`ENABLE_AUTHORITATIVE_ZONE`](#ENABLE_AUTHORITATIVE_ZONE), then, at your domain registrar, set the domain's nameservers to `ns1.$DOMAIN` and `ns2.$DOMAIN` and create glue records for them pointing to [`PUBLIC_IPV4`](#PUBLIC_IPV4). The wildcard TLS certificate and the DNS records are created automatically.
- **Cloudflare DNS**: enable [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) and set [`CLOUDFLARE_API_TOKEN`](#CLOUDFLARE_API_TOKEN) (an API token with DNS edit permission). The wildcard TLS certificate and the DNS records are created automatically. If [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is disabled, you must create the `A` records manually, for [`DOMAIN`](#DOMAIN), `www.$DOMAIN` and every enabled `*_SNI`, pointing to [`PUBLIC_IPV4`](#PUBLIC_IPV4). Keep the **Proxy status** disabled (DNS only).

Allow some time for the DNS changes to propagate, then bring the containers up.

```sh
docker compose up -d
```

## 🧑‍💼 Managing Users

See the [user management](bypasshub/README.md) page.

## 🔌 Connecting

Get the [`Xray-core`](https://github.com/XTLS/Xray-core) and [`OpenConnect`](https://gitlab.com/openconnect/openconnect) clients for your devices.

**Xray-core**

In your client, add a subscription with the following URL and the user's credentials.

```
https://$DOMAIN:$TLS_PORT/subscription?username=USERNAME&uuid=PASSWORD
```

> **Note**  
> Add `&json=true` to the subscription URL to get `Xray-core` JSON configurations instead of share URLs. Some protocols, such as `MASQUE`, can't be represented as share URLs and are only available in the JSON format.

> **Note**  
> You can provide a custom subscription by placing `subscription.txt` (share URLs, one per line) and/or `subscription.json` (an `Xray-core` config or a list of them) in `.data/bypasshub/subscription`. Its content is appended to the generated subscription, and variables (e.g. `$DOMAIN`, `$PASSWORD`, ...) are replaced with their values.

<details>
<summary><b> Manual server settings</b></summary>

<br>

If your client does not support subscriptions, you can add each server manually with these values.

**VLESS TCP**

```
Protocol: VLESS
Address: $VLESS_TCP_SNI
Port: $TLS_PORT
UUID: PASSWORD
Flow: xtls-rprx-vision
Transport Network: RAW
Security: TLS
```

**VLESS XHTTP**

```
Protocol: VLESS
Address: $VLESS_XHTTP_SNI
Port: $TLS_PORT
UUID: PASSWORD
Transport Network: XHTTP
Security: TLS
SNI: $VLESS_XHTTP_SNI
```

**Hysteria2**

```
Protocol: Hysteria2
Address: $HYSTERIA_SNI
Port: $QUIC_PORT
Password: PASSWORD
Transport Network: Hysteria2
Security: TLS
```

**MASQUE**

```
Protocol: MASQUE
Address: $MASQUE_SNI
Port: $QUIC_PORT
Username: USERNAME@$DOMAIN
Password: PASSWORD
Transport Network: MASQUE
Security: TLS
SNI: $MASQUE_SNI
ALPN: h3
```

> **Note**  
> If MASQUE fails to connect because UDP or QUIC is blocked or unstable, you can try `h2` as the ALPN with `$TLS_PORT` as the port.

</details>

**OpenConnect**

In your client, create a new profile with these values.

```
Server: $OCSERV_SNI:$TLS_PORT
Username: USERNAME
Password: PASSWORD
```

> **Note**  
> If you're unable to establish a DTLS connection, disable DTLS in the client's settings. It will use TLS only, which also gives a faster initial connection.

> **Note**  
> If [`OCSERV_KEY`](#OCSERV_KEY) is set, the server address must include the secret key as a query string (`$OCSERV_SNI:$TLS_PORT/?$OCSERV_KEY`).

> **Note**  
> VLESS XHTTP and MASQUE are routed by their SNI, so the client must send the matching `*_SNI` value. VLESS TCP, Hysteria2 and OpenConnect (over DTLS or IPv6) accept any SNI value except the ones defined for other services. If your domain is blocked, you can use the server's IP address ([`PUBLIC_IPV4`](#PUBLIC_IPV4)) as the address instead, and you may also need to allow insecure connections.

## 🌐 Using a CDN

If your server's IP address is blocked or its traffic is throttled, you can place it behind a CDN. Only `VLESS XHTTP` can work this way, because it runs over plain HTTP and free CDN plans usually don't proxy raw TCP or UDP traffic. The following steps use Cloudflare, but other providers should be similar.

- Add your domain to your [Cloudflare dashboard](https://dash.cloudflare.com) and swap the nameservers at your domain registrar to Cloudflare's. Remove the glue records, disable [`ENABLE_AUTHORITATIVE_ZONE`](#ENABLE_AUTHORITATIVE_ZONE), enable [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) and set [`CLOUDFLARE_API_TOKEN`](#CLOUDFLARE_API_TOKEN).
- The DNS records are created automatically with the right proxy settings: **Proxy status** is enabled for [`DOMAIN`](#DOMAIN), `www.$DOMAIN` and [`VLESS_XHTTP_SNI`](#VLESS_XHTTP_SNI), and disabled for the rest, because those services can't work through the CDN. If [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is disabled, create the `A` records manually in the **DNS** panel with the same proxy settings, pointing to [`PUBLIC_IPV4`](#PUBLIC_IPV4).
- In the **SSL/TLS** panel, set the encryption mode to **Full (strict)**. In **Edge Certificates**, set the **Minimum TLS Version** to **TLS 1.3**.
- If [`ENABLE_XRAY_SUBSCRIPTION`](#ENABLE_XRAY_SUBSCRIPTION) is enabled, set the **Caching Level** to **No query string** in the **Configuration** section of the **Caching** panel.
- Make sure [`TLS_PORT`](#TLS_PORT) is a port that Cloudflare proxies (e.g. `443` or `8443`).
- [Connect](#-connecting) with the `VLESS XHTTP` values. If you can't make a successful connection, try other healthy Cloudflare IP addresses as the client's address, keeping the SNI unchanged.
- (Optional) If you only need the CDN, disable the other services to hide your server's IP address from the national firewall. Their `*_SNI` records are removed automatically when [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is enabled. Otherwise, delete them manually from the **DNS** panel.

## 🎭 Dummy Website

Invalid requests and authentication failures get a fake website. An empty HTML template is returned by default, but you can place your own static files in the `.data/bypasshub/static` directory to serve a convincing, unique webpage instead.

> **Note**  
> Authentication failures on MASQUE and OpenConnect return an HTTP error instead of the fake website, 401 and 404 respectively.

> **Warning**  
> `OpenConnect` can be [detected through the exposed SNI](https://gitlab.com/openconnect/ocserv/-/issues/393). Set the [`OCSERV_KEY`](#OCSERV_KEY) parameter to hide the server identity.

## 🛠️ Additional Configurations

For `Xray-core`, you can place [additional configuration](https://xtls.github.io/en/config/features/multiple.html) files in the `.data/xray/configs` directory (e.g. to block BitTorrent traffic).

For `OpenConnect`, you can place [user-based configuration](http://ocserv.gitlab.io/www/manual.html) files in the `.data/ocserv/configs` directory (e.g. to give the user a static IP address). The file name must match the username.

## 🔐 DNSSEC

To secure the exchanged data of your authoritative DNS zone, enable the [`ENABLE_DNSSEC`](#ENABLE_DNSSEC) parameter (it requires [`ENABLE_AUTHORITATIVE_ZONE`](#ENABLE_AUTHORITATIVE_ZONE)) and restart the container to generate the keys.

```sh
docker compose restart bind --no-deps
```

Then run the following command and set the printed keys on your parent domain at your domain registrar.

```sh
docker compose exec bind \
    bash -c "dig @localhost dnskey $DOMAIN | dnssec-dsfromkey -Af - $DOMAIN"
```

## 🌍 IPv6

Enable the [`ENABLE_IPV6`](#ENABLE_IPV6) parameter and set your server's Global Unicast IPv6 address prefix with [`IPV6_PREFIX`](#IPV6_PREFIX), or fill in the rest of the IPv6 parameters manually.

The containers run in routed mode, so each one receives IPv6 traffic directly on its own address. If [`ENABLE_AUTHORITATIVE_ZONE`](#ENABLE_AUTHORITATIVE_ZONE) is enabled, the `AAAA` records are created automatically, but you still need to add `AAAA` glue records for `ns1.$DOMAIN` and `ns2.$DOMAIN` pointing to [`BIND_IPV6`](#BIND_IPV6) at your domain registrar. If [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is enabled, the `AAAA` records are created automatically as well. If it's disabled, create the `AAAA` records manually in the Cloudflare DNS panel and point [`DOMAIN`](#DOMAIN), `www.$DOMAIN` and every enabled `*_SNI` to [`XRAY_IPV6`](#XRAY_IPV6), except [`OCSERV_SNI`](#OCSERV_SNI), which goes to [`OCSERV_IPV6`](#OCSERV_IPV6). The `A` records still point to [`PUBLIC_IPV4`](#PUBLIC_IPV4).

You may also need the following firewall rules in the `FORWARD` chain on the Docker host. They won't be permanent.

```sh
ip6tables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT # Only needed if doesn't already exist
ip6tables -A FORWARD -p ipv6-icmp -j ACCEPT # Only needed if doesn't already exist
ip6tables -A FORWARD -d $IPV6_SUBNET -j ACCEPT
ip6tables -A FORWARD -s $IPV6_SUBNET -o eth0 -j ACCEPT
```

## 🔄 Update

Get the latest source while keeping your `.env`:

```sh
git stash && \
    git pull && \
    git checkout stash -- .env && \
    git stash drop
```

Then rebuild and restart the containers:

```sh
docker compose build --no-cache && \
    docker compose up -d
```

## 🗑️ Uninstall

If [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is enabled, remove the DNS records it created from Cloudflare.

```sh
docker compose exec bypasshub bypasshub dns cloudflare remove
```

If you don't need the generated certificates anymore, you can revoke them. Replace `revoke` with `delete` to only remove them from the disk.

```sh
docker compose exec certbot certbot revoke \
    --work-dir /tmp/certbot/lib \
    --logs-dir /tmp/certbot/log \
    --cert-name $DOMAIN
```

To remove everything, run the following command.

```sh
docker compose down --volumes --rmi all
```

# 🔧 **Configuration**

All the configurations take place in the `.env` file. It's also possible to provide these parameters as environment variables, which override the values in the config file.

> **Note**  
> All the parameters that start with `ENABLE_` are switches. Their value evaluates to `true` if set to anything (including the empty value) or to `false` if the variable is commented out or removed entirely.


Variable                                                              | Type   | Description
--------------------------------------------------------------------- | :----: | -----------
<span id="ENABLE_VLESS_TCP">ENABLE_VLESS_TCP</span>                   | switch | Enables the `VLESS TCP` proxy protocol.
<span id="ENABLE_VLESS_XHTTP">ENABLE_VLESS_XHTTP</span>               | switch | Enables the `VLESS XHTTP` proxy protocol.
<span id="ENABLE_HYSTERIA">ENABLE_HYSTERIA</span>                     | switch | Enables the `Hysteria2` proxy protocol.
<span id="ENABLE_MASQUE">ENABLE_MASQUE</span>                         | switch | Enables the `MASQUE` proxy protocol.
<span id="ENABLE_OCSERV">ENABLE_OCSERV</span>                         | switch | Enables the `OpenConnect` VPN server.
<span id="DOMAIN">DOMAIN</span>                                       | string | The domain to use for the services and the TLS certificate.
<span id="VLESS_TCP_SNI">VLESS_TCP_SNI</span>                         | string | The SNI value for routing traffic to the `VLESS TCP` proxy.
<span id="VLESS_XHTTP_SNI">VLESS_XHTTP_SNI</span>                     | string | The SNI value for routing traffic to the `VLESS XHTTP` proxy.
<span id="HYSTERIA_SNI">HYSTERIA_SNI</span>                           | string | The SNI value for routing traffic to the `Hysteria2` proxy.
<span id="MASQUE_SNI">MASQUE_SNI</span>                               | string | The SNI value for routing traffic to the `MASQUE` proxy.
<span id="OCSERV_SNI">OCSERV_SNI</span>                               | string | The SNI value for routing traffic to the `OpenConnect` VPN server.
<span id="TLS_PORT">TLS_PORT</span>                                   | number | The TCP port for the TLS-based connections.
<span id="DTLS_PORT">DTLS_PORT</span>                                 | number | The UDP port for the `OpenConnect` VPN server's DTLS protocol.
<span id="QUIC_PORT">QUIC_PORT</span>                                 | number | The UDP port for the QUIC-based connections.
<span id="ENABLE_AUTHORITATIVE_ZONE">ENABLE_AUTHORITATIVE_ZONE</span> | switch | Enables the built-in DNS server as the authoritative DNS zone for the provided [`DOMAIN`](#DOMAIN).
<span id="ENABLE_DNSSEC">ENABLE_DNSSEC</span>                         | switch | Enables DNSSEC for the built-in DNS server's authoritative zone. Requires [`ENABLE_AUTHORITATIVE_ZONE`](#ENABLE_AUTHORITATIVE_ZONE) to be enabled.
<span id="ENABLE_CLOUDFLARE_DNS">ENABLE_CLOUDFLARE_DNS</span>         | switch | Automatically creates and updates the `A` and `AAAA` DNS records of the enabled services' domains in Cloudflare. If [`ENABLE_VLESS_XHTTP`](#ENABLE_VLESS_XHTTP) is enabled, the [`VLESS_XHTTP_SNI`](#VLESS_XHTTP_SNI) record will be proxied through Cloudflare.
<span id="DNS_CACHE_SIZE">DNS_CACHE_SIZE</span>                       | number | The built-in DNS server's cache size in MB. The value of `0` dedicates all the available memory.
<span id="DNS_IPV4">DNS_IPV4</span>                                   | string | The IPv4 address for forwarding the DNS queries.
<span id="DNS_IPV6">DNS_IPV6</span>                                   | string | The IPv6 address for forwarding the DNS queries.
<span id="PUBLIC_IPV4">PUBLIC_IPV4</span>                             | string | The `Docker` host public IPv4 address. The provided [`DOMAIN`](#DOMAIN) is resolved to this address.
<span id="OCSERV_IPV4_SUBNET">OCSERV_IPV4_SUBNET</span>               | string | The `OpenConnect` VPN server's IPv4 network address.
<span id="ENABLE_IPV6">ENABLE_IPV6</span>                             | switch | Enables the IPv6 for the containers.
<span id="IPV6_PREFIX">IPV6_PREFIX</span>                             | string | The `Docker` host Global Unicast IPv6 address prefix. It can be used as a shorthand for the other IPv6 parameters.
<span id="IPV6_SUBNET">IPV6_SUBNET</span>                             | string | The IPv6 network address for the containers. The network size should not be smaller than `/125`.
<span id="BIND_IPV6">BIND_IPV6</span>                                 | string | The IPv6 address to allocate to the `BIND` container. It must be in the [`IPV6_SUBNET`](#IPV6_SUBNET) range.
<span id="XRAY_IPV6">XRAY_IPV6</span>                                 | string | The IPv6 address to allocate to the `Xray-core` container. It must be in the [`IPV6_SUBNET`](#IPV6_SUBNET) range. The provided [`DOMAIN`](#DOMAIN) is resolved to this address.
<span id="OCSERV_IPV6">OCSERV_IPV6</span>                             | string | The IPv6 address to allocate to the `OpenConnect` container. It must be in the [`IPV6_SUBNET`](#IPV6_SUBNET) range.
<span id="OCSERV_IPV6_SUBNET">OCSERV_IPV6_SUBNET</span>               | string | The `OpenConnect` VPN server's IPv6 network address. It must be in the [`IPV6_SUBNET`](#IPV6_SUBNET) range.
<span id="OCSERV_CLIENTS_IPV6_CIDR">OCSERV_CLIENTS_IPV6_CIDR</span>   | number | The IPv6 network size that is provided to the `OpenConnect` VPN server clients.
<span id="ENABLE_XRAY_SUBSCRIPTION">ENABLE_XRAY_SUBSCRIPTION</span>   | switch | Enables the `Xray-core` clients to access the configs by a subscription URL. Only authorized users have access by providing their credentials.
<span id="CERTBOT_RENEW_BEFORE_DAYS">CERTBOT_RENEW_BEFORE_DAYS</span> | number | The remaining days until the TLS certificate expiration at which it is renewed automatically. The certificate is valid for 90 days. The value of `0` prevents the renewal.
<span id="OCSERV_KEY">OCSERV_KEY</span>                               | string | The optional secret key for masquerading the `OpenConnect` VPN server identity.
<span id="CLOUDFLARE_API_TOKEN">CLOUDFLARE_API_TOKEN</span>           | string | The Cloudflare API token for managing the DNS records of the domain. It is used for the `TXT` records during the TLS certificate generation and, if [`ENABLE_CLOUDFLARE_DNS`](#ENABLE_CLOUDFLARE_DNS) is enabled, for the `A` and `AAAA` records of the services. The token requires the `Zone:DNS:Edit` permission.
<span id="ENABLE_API">ENABLE_API</span>                               | switch | Enables the [user management API](bypasshub/README.md#-api).
<span id="ENABLE_API_UI">ENABLE_API_UI</span>                         | switch | Enables the web-based UI for interacting with the API.
<span id="API_KEY">API_KEY</span>                                     | string | The secret key for authenticating the API requests.
