#!/usr/bin/env bash
set -e
# AgriVibe on Google Cloud (an "equivalent virtual server", spec Part C): VM, firewall, static IP and a budget alert.
# Run in Google Cloud Shell. Required:
#   SSH_PUBKEY  your public key, e.g. "ssh-ed25519 AAAA... you@laptop" (log in as ubuntu)
#   SSH_SOURCE  the address range allowed to SSH, e.g. "203.0.113.7/32" (or your ISP block if your IP changes)
# Optional: ZONE (default asia-south1-a), TYPE (default e2-standard-2)
#   SSH_PUBKEY="$(cat ~/.ssh/id_ed25519.pub)" SSH_SOURCE=203.0.113.7/32 bash deploy/gcp-setup.sh
PROJECT=$(gcloud config get-value project 2>/dev/null)
[ -z "$PROJECT" ] && PROJECT=$(gcloud projects list --format='value(projectId)' --limit=1) && gcloud config set project "$PROJECT" >/dev/null
echo "project: $PROJECT"
: "${SSH_PUBKEY:?set SSH_PUBKEY to your public key}" "${SSH_SOURCE:?set SSH_SOURCE to the range allowed to SSH}"
ZONE=${ZONE:-asia-south1-a}; REGION=${ZONE%-*}; TYPE=${TYPE:-e2-standard-2}; MYNET=$SSH_SOURCE
echo "==> enabling Compute Engine (first time takes about a minute)"
gcloud services enable compute.googleapis.com
gcloud compute addresses describe agrivibe-ip --region $REGION >/dev/null 2>&1 || gcloud compute addresses create agrivibe-ip --region $REGION
IP=$(gcloud compute addresses describe agrivibe-ip --region $REGION --format='value(address)'); echo "static IP: $IP"
fw() { gcloud compute firewall-rules describe "$1" >/dev/null 2>&1 || gcloud compute firewall-rules create "$@" >/dev/null; echo "firewall: $1"; }
fw agrivibe-allow-7860  --network default --direction INGRESS --action ALLOW --rules tcp:7860 --source-ranges 0.0.0.0/0 --target-tags agrivibe --priority 900
fw agrivibe-allow-ssh   --network default --direction INGRESS --action ALLOW --rules tcp:22 --source-ranges $MYNET --target-tags agrivibe --priority 900
fw agrivibe-deny-ssh    --network default --direction INGRESS --action DENY  --rules tcp:22,tcp:3389 --source-ranges 0.0.0.0/0 --target-tags agrivibe --priority 950
fw agrivibe-deny-other  --network default --direction INGRESS --action DENY  --rules tcp:8000,tcp:8001,tcp:7861 --source-ranges 0.0.0.0/0 --target-tags agrivibe --priority 950
cat > /tmp/startup.sh <<'SU'
#!/bin/bash
[ -f /var/log/agrivibe-setup.done ] && exit 0
curl -fsSL https://raw.githubusercontent.com/lahiruweerasingha/agrivibes/main/deploy/ec2-setup.sh -o /tmp/ec2-setup.sh
sudo -u ubuntu -H bash /tmp/ec2-setup.sh > /var/log/agrivibe-setup.log 2>&1 && touch /var/log/agrivibe-setup.done
SU
echo "ubuntu:$SSH_PUBKEY" > /tmp/keys.txt
if ! gcloud compute instances describe agrivibe-prod --zone $ZONE >/dev/null 2>&1; then
  gcloud compute instances create agrivibe-prod --zone $ZONE --machine-type $TYPE \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud --boot-disk-size 30GB --boot-disk-type pd-balanced \
    --address $IP --tags agrivibe --metadata-from-file startup-script=/tmp/startup.sh,ssh-keys=/tmp/keys.txt
fi
echo "==> budget alert (best effort)"
BA=$(gcloud billing projects describe $PROJECT --format='value(billingAccountName)' 2>/dev/null | sed 's#billingAccounts/##')
if [ -n "$BA" ]; then
  gcloud services enable billingbudgets.googleapis.com >/dev/null 2>&1 || true
  CUR=$(gcloud billing accounts describe $BA --format='value(currencyCode)' 2>/dev/null)
  case "$CUR" in USD) AMT=25USD;; LKR) AMT=7500LKR;; INR) AMT=2100INR;; *) AMT="";; esac
  if [ -n "$AMT" ]; then gcloud billing budgets create --billing-account=$BA --display-name=agrivibe-budget --budget-amount=$AMT \
      --threshold-rule=percent=0.5 --threshold-rule=percent=0.8 --threshold-rule=percent=1.0 >/dev/null 2>&1 \
      && echo "budget: $AMT with alerts at 50/80/100%" || echo "budget: skipped (create it in Billing > Budgets & alerts)"; else echo "budget: currency $CUR, create it in Billing > Budgets & alerts"; fi
fi
echo; echo "=============================================="; echo "  DONE.  Server IP:  $IP   ($TYPE, $ZONE)"; echo "=============================================="
