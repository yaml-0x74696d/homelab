# roadblock 5: calico routes node -> remote pod unwrapped (VXLANCrossSubnet), source = node ip, zone kube
# zone kube rejects forwarding into cali* interfaces. this policy lets nodes reach pod ips, nothing else
# priority -1 (default) = runs before the zone rules. revisit when the production stack is picked
f="firewall-cmd -q --permanent"
$f --new-policy=node-to-pod
$f --policy=node-to-pod --add-ingress-zone=kube
$f --policy=node-to-pod --add-egress-zone=ANY
$f --policy=node-to-pod --add-rich-rule='rule family="ipv4" destination address="10.42.0.0/16" accept'
firewall-cmd -q --reload
echo "$(hostname): $(firewall-cmd --info-policy=node-to-pod | grep -E 'ingress|egress|rule' | tr -s ' ' | tr '\n' ' ')"
