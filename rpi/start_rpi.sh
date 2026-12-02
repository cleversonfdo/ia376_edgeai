#!/usr/bin/env bash
# Sobe o L2 "rpi-fog": VM QEMU arm64 (Cortex-A72) com Debian 12.
# Padrão: 2 vCPU, 1 GB e prioridade baixa (nice 10). A emulação (TCG) consome
# um núcleo do notebook por vCPU ocupada; com 4 vCPU / 4 GB o notebook chegou a
# travar durante a demonstração (23/11). O fog usa ~5 MB de RAM.
# Para mudar: RPI_CPUS=4 RPI_MEM=4096 RPI_NICE=0 bash rpi/start_rpi.sh
#
#   ./rpi/start_rpi.sh            # sobe (cria disco e cloud-init no primeiro uso)
#   ./rpi/start_rpi.sh --reset    # apaga o disco da VM e recomeça do zero
#
# Portas do notebook repassadas para a VM:
#   1883 -> MQTT (os ESP32 continuam usando o IP do notebook)
#   2222 -> SSH  (ssh rpi-fog / VS Code Remote-SSH)
#   9090 -> Cockpit (painel web do "Pi")
# Console: este terminal. Sair do QEMU: Ctrl-A e depois X.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
IMG_DIR="$HERE/images"
BASE="$IMG_DIR/debian-12-genericcloud-arm64.qcow2"
DISK="$IMG_DIR/rpi-fog.qcow2"
SEED="$IMG_DIR/seed.img"
KEY="$HERE/.ssh/id_rpi"
EFI="/usr/share/qemu-efi-aarch64/QEMU_EFI.fd"
DISK_SIZE="8G"

die() { echo "ERRO: $*" >&2; exit 1; }

command -v qemu-system-aarch64 >/dev/null || die "instale: sudo apt install qemu-system-arm qemu-efi-aarch64 qemu-utils cloud-image-utils"
command -v cloud-localds >/dev/null      || die "instale: sudo apt install cloud-image-utils"
[ -f "$EFI" ]  || die "firmware UEFI não encontrado em $EFI (pacote qemu-efi-aarch64)"
[ -f "$BASE" ] || die "imagem base ausente: $BASE (veja rpi/README.md, passo 2)"

if [ "${1:-}" = "--reset" ]; then
  rm -f "$DISK" "$SEED"
  echo "disco da VM apagado; será recriado"
fi

# chave SSH própria do rpi-fog (não mexe nas chaves do usuário)
if [ ! -f "$KEY" ]; then
  mkdir -p "$HERE/.ssh" && chmod 700 "$HERE/.ssh"
  ssh-keygen -q -t ed25519 -N "" -C "pi@rpi-fog" -f "$KEY"
fi

# disco da VM: camada sobre a imagem base (a base fica intacta)
if [ ! -f "$DISK" ]; then
  qemu-img create -q -f qcow2 -F qcow2 -b "$BASE" "$DISK" "$DISK_SIZE"
  rm -f "$SEED"
  echo "disco criado: $DISK ($DISK_SIZE)"
fi

# cloud-init (NoCloud): user-data com a chave pública inserida
if [ ! -f "$SEED" ]; then
  tmp="$(mktemp -d)"
  sed "s|__SSH_PUBKEY__|$(cat "$KEY.pub")|" "$HERE/cloud-init/user-data.tpl" > "$tmp/user-data"
  cloud-localds "$SEED" "$tmp/user-data" "$HERE/cloud-init/meta-data"
  rm -rf "$tmp"
  echo "cloud-init gerado: $SEED (primeiro boot instala pacotes: pode levar 10-20 min emulado)"
fi

# a porta 1883 do notebook precisa estar livre (Mosquitto do Docker parado)
for p in 1883 2222 9090; do
  if ss -ltnH "( sport = :$p )" | grep -q .; then
    die "porta $p ocupada no notebook. Para 1883: cd infra && docker compose stop mosquitto fog-service"
  fi
done

CPUS="${RPI_CPUS:-2}"; MEM="${RPI_MEM:-1024}"; NICE="${RPI_NICE:-10}"
echo "subindo rpi-fog (arm64 emulado, ${CPUS} vCPU, ${MEM} MB, nice ${NICE}). Sair: Ctrl-A, X"
exec nice -n "$NICE" qemu-system-aarch64 \
  -name rpi-fog \
  -machine virt -cpu cortex-a72 -smp "$CPUS" -m "$MEM" \
  -accel tcg,thread=multi \
  -bios "$EFI" \
  -drive if=virtio,file="$DISK",format=qcow2 \
  -drive if=virtio,file="$SEED",format=raw \
  -netdev user,id=n0,hostname=rpi-fog,hostfwd=tcp::1883-:1883,hostfwd=tcp::2222-:22,hostfwd=tcp::9090-:9090 \
  -device virtio-net-pci,netdev=n0 \
  -rtc base=utc,clock=host \
  -nographic
