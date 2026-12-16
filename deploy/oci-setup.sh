#!/usr/bin/env bash
# AgriVibe on Oracle Cloud "Always Free" (an "equivalent virtual server", spec Part C).
# Run in OCI Cloud Shell. Creates a VCN, an internet gateway, a security list (7860 public, 22 from one range,
# nothing else), a public subnet and an Ampere A1 VM (ARM, within the Always Free limits), then installs AgriVibe.
# Required:
#   SSH_PUBKEY  your public key, e.g. "ssh-ed25519 AAAA... you@laptop" (log in as ubuntu)
#   SSH_SOURCE  the range allowed to SSH, e.g. "203.0.113.7/32" (or your ISP block if your IP changes)
# Optional: COMPARTMENT (default: the tenancy root), OCPUS (default 2), MEMORY_GB (default 12)
#   SSH_PUBKEY="$(cat ~/.ssh/id_ed25519.pub)" SSH_SOURCE=203.0.113.7/32 bash deploy/oci-setup.sh
set -u
: "${SSH_PUBKEY:?set SSH_PUBKEY to your public key}" "${SSH_SOURCE:?set SSH_SOURCE to the range allowed to SSH}"
C=${COMPARTMENT:-${OCI_TENANCY:-}}
[ -z "$C" ] && { echo "Set COMPARTMENT to your tenancy OCID (Profile menu -> Tenancy)"; exit 1; }
OCPUS=${OCPUS:-2}; MEMORY_GB=${MEMORY_GB:-12}
q() { "$@" --raw-output 2>/tmp/oci-err.txt || { echo "FAILED: $*"; cat /tmp/oci-err.txt; exit 1; }; }
echo "region: ${OCI_REGION:-?}  compartment: $C"

VCN=$(oci network vcn list -c "$C" --display-name agrivibe-vcn --query 'data[0].id' --raw-output 2>/dev/null)
if [ -z "$VCN" ] || [ "$VCN" = "null" ]; then
  echo "==> creating the network"
  VCN=$(q oci network vcn create -c "$C" --cidr-blocks '["10.0.0.0/16"]' --display-name agrivibe-vcn --dns-label agrivibe \
        --wait-for-state AVAILABLE --query data.id)
fi
IGW=$(oci network internet-gateway list -c "$C" --vcn-id "$VCN" --query 'data[0].id' --raw-output 2>/dev/null)
if [ -z "$IGW" ] || [ "$IGW" = "null" ]; then
  IGW=$(q oci network internet-gateway create -c "$C" --vcn-id "$VCN" --is-enabled true --display-name agrivibe-igw \
        --wait-for-state AVAILABLE --query data.id)
fi
RT=$(q oci network vcn get --vcn-id "$VCN" --query 'data."default-route-table-id"')
oci network route-table update --rt-id "$RT" --force \
  --route-rules "[{\"destination\":\"0.0.0.0/0\",\"destinationType\":\"CIDR_BLOCK\",\"networkEntityId\":\"$IGW\"}]" >/dev/null
# Only 7860 (everyone) and 22 (one range) are open; 8000, 8001 and 7861 are not reachable from outside.
INGRESS="[{\"source\":\"0.0.0.0/0\",\"protocol\":\"6\",\"isStateless\":false,\"tcpOptions\":{\"destinationPortRange\":{\"min\":7860,\"max\":7860}}},
{\"source\":\"$SSH_SOURCE\",\"protocol\":\"6\",\"isStateless\":false,\"tcpOptions\":{\"destinationPortRange\":{\"min\":22,\"max\":22}}}]"
SL=$(oci network security-list list -c "$C" --vcn-id "$VCN" --display-name agrivibe-sl --query 'data[0].id' --raw-output 2>/dev/null)
if [ -z "$SL" ] || [ "$SL" = "null" ]; then
  SL=$(q oci network security-list create -c "$C" --vcn-id "$VCN" --display-name agrivibe-sl \
       --egress-security-rules '[{"destination":"0.0.0.0/0","protocol":"all","isStateless":false}]' \
       --ingress-security-rules "$INGRESS" --wait-for-state AVAILABLE --query data.id)
fi
SUBNET=$(oci network subnet list -c "$C" --vcn-id "$VCN" --display-name agrivibe-subnet --query 'data[0].id' --raw-output 2>/dev/null)
if [ -z "$SUBNET" ] || [ "$SUBNET" = "null" ]; then
  SUBNET=$(q oci network subnet create -c "$C" --vcn-id "$VCN" --cidr-block 10.0.0.0/24 --display-name agrivibe-subnet \
           --dns-label pub --route-table-id "$RT" --security-list-ids "[\"$SL\"]" --wait-for-state AVAILABLE --query data.id)
fi

IMG=$(q oci compute image list -c "$C" --operating-system "Canonical Ubuntu" --operating-system-version "24.04" \
      --shape VM.Standard.A1.Flex --sort-by TIMECREATED --sort-order DESC --query 'data[0].id')
echo "$SSH_PUBKEY" > /tmp/agrivibe_key.pub
cat > /tmp/agrivibe-init.sh <<'SU'
#!/bin/bash
# Oracle's Ubuntu images ship with a host firewall that rejects everything but SSH: open the frontend port too.
iptables -I INPUT -p tcp --dport 7860 -j ACCEPT
netfilter-persistent save || true
[ -f /var/log/agrivibe-setup.done ] && exit 0
curl -fsSL https://raw.githubusercontent.com/lahiruweerasingha/agrivibes/main/deploy/ec2-setup.sh -o /tmp/ec2-setup.sh
sudo -u ubuntu -H bash /tmp/ec2-setup.sh > /var/log/agrivibe-setup.log 2>&1 && touch /var/log/agrivibe-setup.done
SU

ID=""
for AD in $(oci iam availability-domain list -c "$C" --query 'data[].name' --raw-output | tr -d '[]",'); do
  for SIZE in "$OCPUS $MEMORY_GB" "1 6"; do
    set -- $SIZE
    echo "==> trying VM.Standard.A1.Flex ($1 OCPU, $2 GB) in $AD"
    ID=$(oci compute instance launch -c "$C" --availability-domain "$AD" --shape VM.Standard.A1.Flex \
         --shape-config "{\"ocpus\":$1,\"memoryInGBs\":$2}" --image-id "$IMG" --subnet-id "$SUBNET" --assign-public-ip true \
         --display-name agrivibe-prod --ssh-authorized-keys-file /tmp/agrivibe_key.pub --user-data-file /tmp/agrivibe-init.sh \
         --boot-volume-size-in-gbs 50 --wait-for-state RUNNING --query data.id --raw-output 2>/tmp/oci-err.txt) && break 2
    echo "    not available: $(grep -o '"message": "[^"]*' /tmp/oci-err.txt | head -1 | cut -c13-200)"
    ID=""
  done
done
if [ -z "$ID" ]; then
  echo "No Always Free ARM capacity right now (a common Oracle message). Wait 10-30 minutes and run this again;"
  echo "the network is kept, so a rerun only retries the VM."
  exit 1
fi
IP=$(q oci compute instance list-vnics --instance-id "$ID" --query 'data[0]."public-ip"')
echo; echo "=============================================="; echo "  DONE.  Server IP:  $IP   (user ubuntu)"; echo "=============================================="
