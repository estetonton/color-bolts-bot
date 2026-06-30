#!/data/data/com.termux/files/usr/bin/bash
echo "=== Color Bolts Sort Bot v2 - Instalacion ==="

# Permisos
termux-setup-storage

# Paquetes base
pkg update -y && pkg upgrade -y
pkg install -y python python-pip opencv-python tesseract git

# Python packages
pip install numpy opencv-python pillow

echo ""
echo "============================================"
echo "  INSTALACION COMPLETADA!"
echo "============================================"
echo ""
echo "1. Copia los archivos a ~/color_bolts_bot/"
echo "2. Captura templates: python capture_templates.py"
echo "3. Ejecuta bot: python bot.py"
echo ""
echo "Si no tienes Termux:API, instalalo desde F-Droid:"
echo "  https://f-droid.org/packages/com.termux.api/"
echo "Luego: pkg install termux-api"
echo ""
echo "Para permisos de captura de pantalla:"
echo "  Ve a Ajustes > Apps > Termux > Permisos > activar"
echo "  'Mostrar sobre otras apps' y 'Modificar ajustes del sistema'"
