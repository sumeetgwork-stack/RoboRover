#!/usr/bin/env bash
set -euo pipefail

# RoboRover Raspberry Pi 5 Automated Setup Script
# Usage: ./install_pi.sh [CONTROL_ROOM_PC_IP]

CONTROL_ROOM_IP="${1:-192.168.4.2}"
ROVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CURRENT_USER="$(whoami)"

echo "======================================================="
echo "  RoboRover Raspberry Pi 5 Setup"
echo "  Directory:        ${ROVER_DIR}"
echo "  User:             ${CURRENT_USER}"
echo "  Control Room IP:  ${CONTROL_ROOM_IP}"
echo "======================================================="

# 1. System packages for camera & OpenCV
sudo apt update
sudo apt install -y python3-venv python3-picamera2 python3-opencv

# 2. Serial & camera group permissions
sudo usermod -aG dialout,video "${CURRENT_USER}" || true

# 3. Create venv with system site-packages (keeps apt picamera2 accessible)
python3 -m venv "${ROVER_DIR}/venv" --system-site-packages
"${ROVER_DIR}/venv/bin/pip" install --upgrade pip
"${ROVER_DIR}/venv/bin/pip" install pyserial numpy pandas scikit-learn xgboost joblib

# 4. Configure auto-connect to Operator ESP32 Wi-Fi AP (if nmcli is present)
if command -v nmcli >/dev/null 2>&1; then
    echo "Configuring Wi-Fi auto-connect to RoboRover_BaseStation..."
    sudo nmcli device wifi connect "RoboRover_BaseStation" password "RoboRoverBase123" || true
    sudo nmcli connection modify "RoboRover_BaseStation" connection.autoconnect yes || true
fi

# 5. Install and enable systemd auto-start service with actual user & path
SERVICE_TMP="/tmp/roborover-pi.service"
sed -e "s|^User=.*|User=${CURRENT_USER}|" \
    -e "s|^WorkingDirectory=.*|WorkingDirectory=${ROVER_DIR}|" \
    -e "s|^ExecStart=.*|ExecStart=${ROVER_DIR}/venv/bin/python3 -m rover.rover_service|" \
    -e "s|CONTROL_ROOM_HOST=.*\"|CONTROL_ROOM_HOST=${CONTROL_ROOM_IP}\"|" \
    "${ROVER_DIR}/rover/roborover-pi.service" > "${SERVICE_TMP}"

sudo cp "${SERVICE_TMP}" /etc/systemd/system/roborover-pi.service
rm -f "${SERVICE_TMP}"

sudo systemctl daemon-reload
sudo systemctl enable roborover-pi.service
sudo systemctl restart roborover-pi.service

echo ""
echo "Setup complete! Check service logs with:"
echo "  sudo systemctl status roborover-pi.service"
echo "  journalctl -u roborover-pi.service -f"
