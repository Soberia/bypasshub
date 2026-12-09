#!/usr/bin/env sh

shared=$([ "$ENABLE_OCSERV" = true ] && [ "$DTLS_PORT" = "$QUIC_PORT" ] && echo true)

# Configuring the firewall and rejecting clients
# access to the host and container's network
for ip in ip ip6; do
    ${ip}tables -P FORWARD DROP
    ${ip}tables -P INPUT DROP
    ${ip}tables -A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
    ${ip}tables -A INPUT -i lo -j ACCEPT
    ${ip}tables -A INPUT -i eth0 -p tcp --dport $TLS_PORT -j ACCEPT
    ${ip}tables -A OUTPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT

    if [ "$shared" = true ] ||
        [ "$ENABLE_MASQUE" = true ] ||
        [ "$ENABLE_HYSTERIA" = true ];
    then
        ${ip}tables -A INPUT -i eth0 -p udp --dport $QUIC_PORT -j ACCEPT
    fi

    if [ "$ENABLE_OCSERV" = true ] && [ "$shared" != true ]; then
        ${ip}tables -A INPUT -i eth0 -p udp --dport $DTLS_PORT -j ACCEPT
    fi
done

iptables -A OUTPUT -d $BIND_IPV4 -p tcp --dport 53 -j ACCEPT
iptables -A OUTPUT -d $BIND_IPV4 -p udp --dport 53 -j ACCEPT
iptables -A OUTPUT -d $OCSERV_IPV4 -p tcp --dport $TLS_PORT -j ACCEPT
iptables -A OUTPUT -d $OCSERV_IPV4 -p udp --dport $DTLS_PORT -j ACCEPT
iptables -A OUTPUT -d 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16 -j DROP

ip6tables -A OUTPUT -d $BIND_IPV6 -p tcp --dport 53 -j ACCEPT
ip6tables -A OUTPUT -d $BIND_IPV6 -p udp --dport 53 -j ACCEPT
ip6tables -A OUTPUT -d $OCSERV_IPV6 -p tcp --dport $TLS_PORT -j ACCEPT
ip6tables -A OUTPUT -d $OCSERV_IPV6 -p udp --dport $DTLS_PORT -j ACCEPT
ip6tables -A OUTPUT -d $IPV6_SUBNET,fc00::/7,fe80::/10 -j DROP
ip6tables -A INPUT -i eth0 -p ipv6-icmp -j ACCEPT
