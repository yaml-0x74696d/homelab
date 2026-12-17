# firewalld zones as run on kube-1..3 (Part 2). firewall-cmd takes one option kind per call
sudo dnf -y -q install firewalld
sudo systemctl enable --now firewalld
f="sudo firewall-cmd -q --permanent"
$f --new-zone=kube
$f --zone=kube --add-source=10.10.0.0/24
$f --zone=kube --add-service=ssh
$f --zone=kube --add-port={6443,2379-2380,10250,10257,10259}/tcp
$f --zone=trusted --add-source=10.42.0.0/16 --add-source=10.43.0.0/16
$f --zone=public --add-port=6443/tcp
$f --zone=public --remove-service=cockpit --remove-service=dhcpv6-client
sudo firewall-cmd -q --reload

# round 1 flannel: VXLAN between the nodes
for h in kube-1 kube-2 kube-3; ssh $h "sudo firewall-cmd -q --permanent --zone=kube --add-port=8472/udp && sudo firewall-cmd -q --reload"; end

# round 2 calico: flannel's vxlan out, typha in (calico-node talks to typha, the operator always deploys it)
for h in kube-1 kube-2 kube-3; ssh $h "sudo firewall-cmd -q --permanent --zone=kube --remove-port=8472/udp && sudo firewall-cmd -q --permanent --zone=kube --add-port=5473/tcp && sudo firewall-cmd -q --reload"; end

# round 2 calico, roadblock 5: node -> pod forwarding, see firewalld-node-to-pod.sh
for h in kube-1 kube-2 kube-3; scp firewalld-node-to-pod.sh $h:/tmp/; ssh $h 'sudo bash /tmp/firewalld-node-to-pod.sh'; end
