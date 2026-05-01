#!/usr/bin/env python3
"""
Instalador Automático - Network Monitor
Configura todo automáticamente
"""

import os
import sys
import subprocess
import ctypes
import shutil
from pathlib import Path

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def main():
    print("=" * 60)
    print("Instalador Network Monitor")
    print("=" * 60)
    print()

    if not is_admin():
        print("Este instalador requiere privilegios de Administrador")
        print("Haz clic derecho → 'Ejecutar como administrador'")
        input("\nPresiona Enter para salir...")
        return

    # Buscar el script network_monitor.py
    script_dir = Path(__file__).parent
    monitor_script = script_dir / "network_monitor.py"

    if not monitor_script.exists():
        print("No se encontró network_monitor.py")
        print(f"Buscado en: {monitor_script}")
        input("\nPresiona Enter para salir...")
        return

    print("Pasos de instalación:")
    print()

    # 1. Verificar dependencias
    print("[1/4] Verificando dependencias...")
    required = ["psutil", "requests"]
    missing = []

    for pkg in required:
        try:
            __import__(pkg)
            print(f"{pkg}")
        except ImportError:
            missing.append(pkg)
            print(f"{pkg} (falta)")

    if missing:
        print("\nInstalando dependencias faltantes...")
        try:
            subprocess.run([sys.executable, "-m", "pip", "install"] + missing, 
                         check=True, capture_output=True)
            print("Dependencias instaladas")
        except Exception as e:
            print(f"Error: {e}")
            input("\nPresiona Enter para salir...")
            return

    # 2. Crear directorio de datos
    print("\n[2/4] Configurando directorio de datos...")
    data_dir = Path(r"C:\ProgramData\NetworkMonitor")
    data_dir.mkdir(parents=True, exist_ok=True)
    print(f"{data_dir}")

    # 3. Copiar script
    print("\n[3/4] Instalando script...")
    dest_script = data_dir / "network_monitor.py"
    shutil.copy2(monitor_script, dest_script)
    print(f"Copiado a: {dest_script}")

    # 4. Configurar inicio automático
    print("\n[4/4] Configurando inicio automático...")
    try:
        result = subprocess.run(
            [sys.executable, str(dest_script), "--startup-add"],
            capture_output=True,
            text=True
        )
        if result.returncode == 0 or "Agregado" in result.stdout:
            print("Inicio automático configurado")
        else:
            print(f"{result.stdout}")
    except Exception as e:
        print(f"Error: {e}")

    # Iniciar ahora
    print("\n" + "=" * 60)
    print("Instalación completada!")
    print("=" * 60)
    print()
    print("¿Deseas iniciar el monitor ahora?")
    resp = input("[S/N]: ").strip().lower()

    if resp in ['', 's', 'si', 'yes']:
        print("\n Iniciando monitor...")
        try:
            # Iniciar detached
            creation_flags = 0x00000200 | 0x08000000 | 0x00000008
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0

            proc = subprocess.Popen(
                [sys.executable, str(dest_script)],
                creationflags=creation_flags,
                startupinfo=startupinfo,
                close_fds=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
            print(f"Monitor iniciado (PID: {proc.pid})")
            print("Recibirás el primer reporte en Telegram en breve...")
        except Exception as e:
            print(f"Error: {e}")

    print()
    print("Comandos útiles:")
    print(f"   Estado:   python {dest_script} --status")
    print(f"   Detener:  python {dest_script} --stop")
    print(f"   Test:     python {dest_script} --test")
    print()
    input("Presiona Enter para salir...")

if __name__ == "__main__":
    main()
