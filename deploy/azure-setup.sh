#!/usr/bin/env bash
# AgriVibe on Azure (an "equivalent virtual server", spec Part C): VM, network security group, static IP.
# Run in Azure Cloud Shell (Bash). Required:
#   SSH_PUBKEY  your public key, e.g. "ssh-ed25519 AAAA... you@laptop" (log in as azureuser)
#   SSH_SOURCE  the address range allowed to SSH, e.g. "203.0.113.7/32" (or your ISP block if your IP changes)
# Optional: LOCATIONS (regions to try in order), SIZES (VM sizes to try in order)
#   SSH_PUBKEY="$(cat ~/.ssh/id_ed25519.pub)" SSH_SOURCE=203.0.113.7/32 bash deploy/azure-setup.sh
# Azure for Students subscriptions only allow some regions, so the script tries several.
set -u
: "${SSH_PUBKEY:?set SSH_PUBKEY to your public key}" "${SSH_SOURCE:?set SSH_SOURCE to the range allowed to SSH}"
RG=agrivibe-rg; NAME=agrivibe-prod
LOCATIONS=${LOCATIONS:-"centralindia southindia southeastasia eastasia uaenorth westeurope eastus"}
SIZES=${SIZES:-"Standard_B2ms Standard_B2s Standard_D2s_v5 Standard_D2as_v5"}
echo "subscription: $(az account show --query name -o tsv)"
for p in Microsoft.Compute Microsoft.Network; do az provider register -n $p >/dev/null 2>&1 || true; done
echo "$SSH_PUBKEY" > /tmp/agrivibe_key.pub
cat > /tmp/agrivibe-init.sh <<'SU'
#!/bin/bash
[ -f /var/log/agrivibe-setup.done ] && exit 0
curl -fsSL https://raw.githubusercontent.com/lahiruweerasingha/agrivibes/main/deploy/ec2-setup.sh -o /tmp/ec2-setup.sh
sudo -u azureuser -H bash /tmp/ec2-setup.sh > /var/log/agrivibe-setup.log 2>&1 && touch /var/log/agrivibe-setup.done
SU
created=""
for LOC in $LOCATIONS; do
  for SIZE in $SIZES; do
    echo "==> trying $SIZE in $LOC"
    az group create -n $RG -l $LOC -o none 2>/dev/null || { az group delete -n $RG --yes 2>/dev/null; az group create -n $RG -l $LOC -o none || continue; }
    if az vm create -g $RG -n $NAME -l $LOC --size $SIZE --image Canonical:ubuntu-24_04-lts:server:latest \
        --admin-username azureuser --ssh-key-values /tmp/agrivibe_key.pub --custom-data /tmp/agrivibe-init.sh \
        --public-ip-sku Standard --public-ip-address-allocation static --public-ip-address agrivibe-ip \
        --nsg agrivibe-nsg --nsg-rule NONE --os-disk-size-gb 30 -o none 2> /tmp/vm-error.txt; then
      created="$SIZE in $LOC"; break 2
    fi
    echo "    not allowed or not available: $(head -c 220 /tmp/vm-error.txt | tr '\n' ' ')"
    az group delete -n $RG --yes 2>/dev/null
  done
done
[ -z "$created" ] && { echo "Could not create a VM in any region/size tried. See /tmp/vm-error.txt"; exit 1; }
az network nsg rule create -g $RG --nsg-name agrivibe-nsg -n allow-frontend-7860 --priority 100 --direction Inbound \
  --access Allow --protocol Tcp --destination-port-ranges 7860 --source-address-prefixes '*' -o none
az network nsg rule create -g $RG --nsg-name agrivibe-nsg -n allow-ssh-one-range --priority 110 --direction Inbound \
  --access Allow --protocol Tcp --destination-port-ranges 22 --source-address-prefixes "$SSH_SOURCE" -o none
# Everything else inbound (8000, 8001, 7861, ...) is denied by the NSG's default DenyAllInBound rule.
IP=$(az network public-ip show -g $RG -n agrivibe-ip --query ipAddress -o tsv)
echo; echo "=============================================="; echo "  DONE.  Server IP:  $IP   ($created, user azureuser)"; echo "=============================================="
