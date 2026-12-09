#!/usr/bin/env bash

trap 'exit' TERM INT

install -d -g users -m 0750 /tmp/xray
rm -f /tmp/xray/*.sock &>/dev/null
ln -fs /dev/shm/xray.json /tmp/xray/xray.json &>/dev/null
cp -f /usr/local/etc/xray/xray.json /dev/shm/xray.json

# Injecting the environment variables
declare -a envs=(
    'DOMAIN'
    'VLESS_XHTTP_SNI'
    'HYSTERIA_SNI'
    'MASQUE_SNI'
    'OCSERV_SNI'
    'TLS_PORT'
    'DTLS_PORT'
    'QUIC_PORT'
)
for env in "${envs[@]}"; do
    sed -i "s|\$$env\b|${!env}|g" /dev/shm/xray.json
done

# Waiting for the users list to be generated
current_time=$(date '+%s')
for (( timeout=50; timeout > 0; timeout-- )); do
    [ -s /tmp/bypasshub/last-generate ] &&
        (( $(< /tmp/bypasshub/last-generate) >= $current_time )) &&
        break
    sleep 0.1
done

# Removing the disabled inbounds and injecting the users
json=$(
    jq -c --rawfile users /tmp/bypasshub/users \
        --arg domain "$DOMAIN" \
        --arg ipv6 "$ENABLE_IPV6" \
        --arg vless_tcp "$ENABLE_VLESS_TCP" \
        --arg vless_xhttp "$ENABLE_VLESS_XHTTP" \
        --arg hysteria "$ENABLE_HYSTERIA" \
        --arg masque "$ENABLE_MASQUE" \
        --arg ocserv "$ENABLE_OCSERV" \
        --arg shared "$([[ $ENABLE_OCSERV = true && $DTLS_PORT = $QUIC_PORT ]] && echo true)" '
        # Parsing users file to a list of objects with email and id
        [$users | splits("\n") | select(length > 0) | [splits("\\s+")]
            | {email: "\(.[0])@\($domain)", id: .[1]}] as $u

        # Filling the users for each inbound
        | (.inbounds[] | select(.tag == "vless-tcp").settings.clients) =
            (if $vless_tcp == "true" then [$u[] | . + {flow: "xtls-rprx-vision"}] else [] end)
        | (.inbounds[] | select(.tag == "vless-xhttp").settings.clients) = $u
        | (.inbounds[] | select(.tag == "hysteria").settings.users) = [$u[] | {email, auth: .id}]
        | (.inbounds[] | select(.tag == "masque").settings.users) = [$u[] | {email, pass: .id}]

        # Removing the disabled services
        | if $vless_xhttp == "true" then . else
            del(.inbounds[] | select(.tag == "vless-xhttp"))
            | (.inbounds[] | select(.tag == "vless-tcp").settings.fallbacks) |=
                map(select(.dest != "@vless-xhttp"))
          end
        | if $hysteria == "true" then . else
            del(.inbounds[] | select(.tag == "hysteria"))
            | del(.routing.rules[] | select(.outboundTag == "hysteria"))
          end
        | if $masque == "true" then . else
            del(.inbounds[] | select(.tag == "masque"))
            | del(.routing.rules[] | select(.outboundTag == "masque"))
          end
        | if $ocserv == "true" then . else
            del(.routing.rules[] | select(.outboundTag == "ocserv-tcp" or .outboundTag == "ocserv-udp"))
          end

        # Sharing the UDP listener when the ports are the same and removing the unused ones
        | if $shared == "true" then
            (.routing.rules[] | select(.outboundTag == "ocserv-udp").inboundTag) = ["entry-quic"]
          else . end
        | if $hysteria == "true" or $masque == "true" or $shared == "true" then . else
            del(.inbounds[] | select(.tag == "entry-quic"))
          end
        | if $ocserv == "true" and $shared != "true" then . else
            del(.inbounds[] | select(.tag == "entry-dtls"))
          end

        # DNS strategy of the main outbound
        | (.outbounds[] | select(.tag == "freedom").streamSettings.sockopt.domainStrategy) =
            (if $ipv6 == "true" then "ForceIP" else "ForceIPv4" end)
    ' /dev/shm/xray.json
) && echo -E "$json" > /dev/shm/xray.json
unset json

exec /usr/local/bin/xray run \
    -config /tmp/xray/xray.json \
    -confdir /usr/local/etc/xray/confs
