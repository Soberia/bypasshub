#!/usr/bin/env sh

# Configuring the firewall and rejecting clients
# access to the host and container's network
iptables -P INPUT DROP
iptables -P FORWARD DROP
iptables -A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
iptables -A INPUT -i lo -j ACCEPT
iptables -A INPUT -i eth0 -p tcp --dport $TLS_PORT -j ACCEPT
iptables -A INPUT -i eth0 -p udp --dport $DTLS_PORT -j ACCEPT
iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
iptables -A FORWARD -i eth0 -d $OCSERV_IPV4_SUBNET -j ACCEPT
iptables -A FORWARD -s $OCSERV_IPV4_SUBNET -o eth0 -d $BIND_IPV4 -p tcp --dport 53 -j ACCEPT
iptables -A FORWARD -s $OCSERV_IPV4_SUBNET -o eth0 -d $BIND_IPV4 -p udp --dport 53 -j ACCEPT
iptables -A FORWARD -s $OCSERV_IPV4_SUBNET -o eth0 -d 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16 -j DROP
iptables -A FORWARD -s $OCSERV_IPV4_SUBNET -o eth0 -j ACCEPT
iptables -t nat -A POSTROUTING -s $OCSERV_IPV4_SUBNET -o eth0 -j MASQUERADE

ip6tables -P INPUT DROP
ip6tables -P FORWARD DROP
ip6tables -A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
ip6tables -A INPUT -i lo -j ACCEPT
ip6tables -A INPUT -i eth0 -p ipv6-icmp -j ACCEPT
ip6tables -A INPUT -i eth0 -p tcp --dport $TLS_PORT -j ACCEPT
ip6tables -A INPUT -i eth0 -p udp --dport $DTLS_PORT -j ACCEPT
ip6tables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
ip6tables -A FORWARD -i eth0 -d $OCSERV_IPV6_SUBNET -j ACCEPT
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -d $BIND_IPV6 -p tcp --dport 53 -j ACCEPT
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -d $BIND_IPV6 -p udp --dport 53 -j ACCEPT
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -d $XRAY_IPV6 -p tcp --dport $TLS_PORT -j ACCEPT
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -d $XRAY_IPV6 -p udp --dport $QUIC_PORT -j ACCEPT
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -d $IPV6_SUBNET,fc00::/7,fe80::/10 -j DROP
ip6tables -A FORWARD -s $OCSERV_IPV6_SUBNET -o eth0 -j ACCEPT
