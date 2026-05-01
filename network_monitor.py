#!/usr/bin/env python3
"""
Network Monitor - Monitoreo completo de red y navegación
Ejecuta en segundo plano, inicia con Windows, envía logs cada 3600s
"""

import os
import sys
import socket
import time
import json
import ctypes
import subprocess
import winreg
import tempfile
import shutil
import sqlite3
import threading
import psutil
import requests
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from collections import defaultdict

# ==============================================================================
# CONFIGURACION
# ==============================================================================

CONFIG = {
    "send_interval": 3600,  # 1 hora
    "data_dir": r"C:\ProgramData\NetworkMonitor",
    "telegram_bot_token": "Your telegram bot token here",
    "telegram_chat_id": "Your telegram chat id here",
    "include_browser_history": True,
    "include_network_connections": True,
    "include_system_info": True,
    "history_limit": 50,
    "connections_limit": 100,
}

# ==============================================================================
# FUNCIONES DE DAEMON/DESVINCULACION DE CONSOLA
# ==============================================================================

def hide_console_window():
    """Oculta la ventana de consola actual"""
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except:
        pass

def is_running_from_console():
    """Detecta si el script fue iniciado desde una consola interactiva"""
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd == 0:
            return False

        parent_pid = psutil.Process().parent()
        parent_name = parent_pid.name().lower() if parent_pid else ""

        if parent_name == "explorer.exe":
            return False

        return True
    except:
        return False

def daemonize():
    """Convierte el proceso en un daemon independiente"""
    if '--daemonized' in sys.argv:
        return False

    python_exe = sys.executable
    script_path = os.path.abspath(__file__)

    args = [python_exe, script_path, '--daemonized']

    for arg in sys.argv[1:]:
        if arg not in ['--console', '-c']:
            args.append(arg)

    creation_flags = 0x00000200 | 0x08000000 | 0x00000008

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0

    try:
        proc = subprocess.Popen(
            args,
            creationflags=creation_flags,
            startupinfo=startupinfo,
            close_fds=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )

        print(f"Monitor iniciado en segundo plano (PID: {proc.pid})")
        print("Esta ventana se cerrará en 2 segundos...")
        time.sleep(2)
        sys.exit(0)

    except Exception as e:
        print(f"Error al iniciar en background: {e}")
        return False

# ==============================================================================
# TELEGRAM SENDER
# ==============================================================================

class TelegramSender:
    def __init__(self, config):
        self.token = config["telegram_bot_token"]
        self.chat_id = config["telegram_chat_id"]
        self.enabled = bool(self.token and self.chat_id)
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    def send_message(self, text):
        if not self.enabled:
            return False

        try:
            max_len = 4000
            parts = []

            while len(text) > max_len:
                cut = text.rfind('\n', 0, max_len)
                if cut == -1:
                    cut = max_len
                parts.append(text[:cut])
                text = text[cut:]
            parts.append(text)

            for part in parts:
                response = requests.post(
                    f"{self.base_url}/sendMessage",
                    json={
                        "chat_id": self.chat_id,
                        "text": part,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True
                    },
                    timeout=30
                )

                if response.status_code != 200:
                    return False

                time.sleep(0.5)

            return True

        except Exception as e:
            return False

# ==============================================================================
# MONITOR DE CONEXIONES DE RED
# ==============================================================================

class NetworkMonitor:
    def __init__(self):
        self.connections_log = []
        self.last_check = 0

    def get_active_connections(self):
        """Obtiene todas las conexiones de red activas"""
        connections = []
        try:
            for conn in psutil.net_connections(kind='inet'):
                try:
                    if conn.status == 'ESTABLISHED' or conn.status == 'CLOSE_WAIT':
                        proc_name = "Unknown"
                        proc_pid = conn.pid

                        if proc_pid:
                            try:
                                proc = psutil.Process(proc_pid)
                                proc_name = proc.name()
                            except:
                                pass

                        local_addr = f"{conn.laddr.ip}:{conn.laddr.port}" if conn.laddr else "N/A"
                        remote_addr = f"{conn.raddr.ip}:{conn.raddr.port}" if conn.raddr else "N/A"

                        # Resolver nombre de dominio si es posible
                        domain = ""
                        if conn.raddr:
                            try:
                                domain = socket.gethostbyaddr(conn.raddr.ip)[0]
                            except:
                                domain = ""

                        connections.append({
                            'process': proc_name,
                            'pid': proc_pid,
                            'local': local_addr,
                            'remote': remote_addr,
                            'domain': domain,
                            'status': conn.status,
                            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                        })
                except:
                    continue

        except Exception as e:
            pass

        return connections

    def format_connections_report(self, connections):
        """Formatea el reporte de conexiones"""
        if not connections:
            return "CONEXIONES DE RED: No hay conexiones activas\n"

        lines = ["=" * 60]
        lines.append("CONEXIONES DE RED ACTIVAS")
        lines.append("=" * 60)
        lines.append(f"Total: {len(connections)} conexiones")
        lines.append("")

        # Agrupar por proceso
        by_process = defaultdict(list)
        for conn in connections:
            by_process[conn['process']].append(conn)

        for proc_name, conns in sorted(by_process.items()):
            lines.append(f"{proc_name} (PID: {conns[0]['pid']})")
            lines.append("-" * 40)

            for conn in conns[:10]:  # Limitar por proceso
                remote = conn['remote']
                domain = f" ({conn['domain']})" if conn['domain'] else ""
                lines.append(f"   {conn['local']} → {remote}{domain}")

            if len(conns) > 10:
                lines.append(f"   ... y {len(conns) - 10} más")
            lines.append("")

        return "\n".join(lines)

# ==============================================================================
# EXTRACTOR DE HISTORIAL DE NAVEGADORES
# ==============================================================================

class BrowserHistoryExtractor:
    def __init__(self):
        self.temp_dir = tempfile.gettempdir()
        self.errors = []

    def _read_sqlite_safe(self, db_path, browser_name, limit=50):
        if not db_path or not os.path.exists(db_path):
            return []

        temp_db = os.path.join(self.temp_dir, f"hist_{browser_name}_{int(time.time())}.db")

        try:
            shutil.copy2(db_path, temp_db)
            if os.path.getsize(temp_db) < 1024:
                return []
        except:
            try:
                with open(db_path, 'rb') as src:
                    with open(temp_db, 'wb') as dst:
                        dst.write(src.read())
            except:
                return []

        try:
            conn = sqlite3.connect(temp_db)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]

            if 'urls' in tables:
                query = """
                    SELECT url, title, 
                           datetime(last_visit_time/1000000-11644473600, 'unixepoch', 'localtime') as visit_time
                    FROM urls 
                    WHERE last_visit_time IS NOT NULL
                    ORDER BY last_visit_time DESC 
                    LIMIT ?
                """
            elif 'moz_places' in tables:
                query = """
                    SELECT url, title,
                           datetime(last_visit_date/1000000, 'unixepoch', 'localtime') as visit_time
                    FROM moz_places 
                    WHERE last_visit_date IS NOT NULL
                    ORDER BY last_visit_date DESC 
                    LIMIT ?
                """
            else:
                conn.close()
                return []

            cursor.execute(query, (limit,))
            results = cursor.fetchall()
            conn.close()

            try:
                os.remove(temp_db)
            except:
                pass

            return [(browser_name, row['url'], row['title'], row['visit_time']) for row in results]

        except Exception as e:
            return []

    def get_chrome_history(self, limit=50):
        paths = [
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Default\History"),
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Profile 1\History"),
        ]
        for path in paths:
            results = self._read_sqlite_safe(path, "Chrome", limit)
            if results:
                return results
        return []

    def get_edge_history(self, limit=50):
        paths = [
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\History"),
        ]
        for path in paths:
            results = self._read_sqlite_safe(path, "Edge", limit)
            if results:
                return results
        return []

    def get_firefox_history(self, limit=50):
        try:
            firefox_path = os.path.expandvars(r"%APPDATA%\Mozilla\Firefox\Profiles")
            if not os.path.exists(firefox_path):
                return []

            profiles = []
            for item in os.listdir(firefox_path):
                profile_path = os.path.join(firefox_path, item)
                if os.path.isdir(profile_path):
                    db_file = os.path.join(profile_path, "places.sqlite")
                    if os.path.exists(db_file) and os.path.getsize(db_file) > 1024:
                        profiles.append((item, db_file))

            if not profiles:
                return []

            profiles.sort(key=lambda x: os.path.getmtime(x[1]), reverse=True)
            return self._read_sqlite_safe(profiles[0][1], "Firefox", limit)
        except:
            return []

    def get_brave_history(self, limit=50):
        paths = [
            os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data\Default\History"),
        ]
        for path in paths:
            if os.path.exists(path):
                results = self._read_sqlite_safe(path, "Brave", limit)
                if results:
                    return results
        return []

    def get_opera_history(self, limit=50):
        paths = [
            os.path.expandvars(r"%APPDATA%\Opera Software\Opera Stable\History"),
            os.path.expandvars(r"%APPDATA%\Opera Software\Opera GX Stable\History"),
        ]
        for path in paths:
            if os.path.exists(path):
                results = self._read_sqlite_safe(path, "Opera", limit)
                if results:
                    return results
        return []

    def get_all_history(self, limit=50):
        all_history = []
        all_history.extend(self.get_chrome_history(limit))
        all_history.extend(self.get_edge_history(limit))
        all_history.extend(self.get_firefox_history(limit))
        all_history.extend(self.get_brave_history(limit))
        all_history.extend(self.get_opera_history(limit))

        all_history.sort(key=lambda x: x[3] if x[3] else "", reverse=True)
        return all_history[:limit]

    def format_history_report(self, history_list):
        if not history_list:
            return "HISTORIAL DE NAVEGACION: No se encontró historial\n"

        lines = ["=" * 60]
        lines.append("HISTORIAL DE NAVEGACION")
        lines.append("=" * 60)
        lines.append("")

        by_browser = defaultdict(list)
        for browser, url, title, timestamp in history_list:
            by_browser[browser].append((url, title, timestamp))

        for browser, items in sorted(by_browser.items()):
            lines.append(f"[{browser}]")
            lines.append("-" * 40)

            for url, title, timestamp in items[:20]:  # Limitar por navegador
                try:
                    domain = urlparse(url).netloc
                except:
                    domain = url.split('/')[2] if '://' in url else url

                display_title = (title[:50] + '...') if title and len(title) > 50 else (title or "Sin titulo")

                lines.append(f"{display_title}")
                lines.append(f"{domain}")
                lines.append(f"{timestamp}")
                lines.append("")

        return "\n".join(lines)

# ==============================================================================
# MONITOR PRINCIPAL
# ==============================================================================

class SystemMonitor:
    def __init__(self, config):
        self.config = config
        self.data_dir = Path(config["data_dir"])
        self.data_dir.mkdir(parents=True, exist_ok=True)

        import logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[logging.FileHandler(self.data_dir / "monitor.log")]
        )
        self.logger = logging.getLogger("NetworkMonitor")

        self.telegram = TelegramSender(config)
        self.browser_extractor = BrowserHistoryExtractor()
        self.network_monitor = NetworkMonitor()

        self.running = False
        self.last_send = 0

    def get_system_info(self):
        return {
            'hostname': socket.gethostname(),
            'user': os.environ.get('USERNAME') or 'Unknown',
            'boot_time': datetime.fromtimestamp(psutil.boot_time()).strftime('%Y-%m-%d %H:%M:%S'),
            'cpu': psutil.cpu_percent(interval=0.5),
            'ram': psutil.virtual_memory().percent,
            'disk': psutil.disk_usage('C:').percent,
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'ip': socket.gethostbyname(socket.gethostname())
        }

    def format_system_report(self, sys_info):
        lines = ["=" * 60]
        lines.append("INFORMACION DEL SISTEMA")
        lines.append("=" * 60)
        lines.append(f"PC: {sys_info['hostname']}")
        lines.append(f"Usuario: {sys_info['user']}")
        lines.append(f"IP Local: {sys_info['ip']}")
        lines.append(f"CPU: {sys_info['cpu']}%")
        lines.append(f"RAM: {sys_info['ram']}%")
        lines.append(f"Disco C: {sys_info['disk']}%")
        lines.append(f"Reporte: {sys_info['timestamp']}")
        lines.append("")
        return "\n".join(lines)

    def create_full_report(self):
        lines = []

        # Info del sistema
        sys_info = self.get_system_info()
        lines.append(self.format_system_report(sys_info))

        # Conexiones de red
        if self.config.get("include_network_connections"):
            self.logger.info("Escaneando conexiones de red...")
            connections = self.network_monitor.get_active_connections()
            lines.append(self.network_monitor.format_connections_report(connections))

        # Historial de navegacion
        if self.config.get("include_browser_history"):
            self.logger.info("Extrayendo historial de navegadores...")
            history = self.browser_extractor.get_all_history(
                self.config.get("history_limit", 50)
            )
            lines.append(self.browser_extractor.format_history_report(history))

        # Pie
        lines.append("=" * 60)
        lines.append(f"Network Monitor | {sys_info['hostname']} | Intervalo: {self.config['send_interval']}s")
        lines.append("=" * 60)

        return "\n".join(lines)

    def save_report(self, report_text):
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = self.data_dir / f"report_{timestamp}.txt"

            with open(filename, 'w', encoding='utf-8') as f:
                f.write(report_text)

            # Limpiar archivos antiguos (mantener últimos 20)
            files = sorted(self.data_dir.glob("report_*.txt"), 
                         key=lambda x: x.stat().st_mtime, reverse=True)
            for old in files[20:]:
                old.unlink()

        except Exception as e:
            self.logger.error(f"Error guardando reporte: {e}")

    def run_cycle(self):
        try:
            self.logger.info("Generando reporte...")

            report = self.create_full_report()
            self.save_report(report)

            now = time.time()
            interval = self.config["send_interval"]

            if now - self.last_send >= interval:
                self.logger.info("Enviando a Telegram...")

                success = self.telegram.send_message(report)

                if success:
                    self.last_send = now
                    self.logger.info("Reporte enviado correctamente")
                else:
                    self.logger.error("Error enviando reporte")
            else:
                self.logger.info(f"Esperando intervalo... ({int(interval - (now - self.last_send))}s restantes)")

        except Exception as e:
            self.logger.error(f"Error en ciclo: {e}", exc_info=True)

    def run_daemon(self):
        """Ejecuta el monitor en modo daemon"""
        self.logger.info("=" * 60)
        self.logger.info("Network Monitor - Iniciado")
        self.logger.info(f"Intervalo: {self.config['send_interval']} segundos ({self.config['send_interval']/3600:.1f} horas)")
        self.logger.info(f"PID: {os.getpid()}")
        self.logger.info("=" * 60)

        # Notificación de inicio
        try:
            self.telegram.send_message(
                f"<b>Network Monitor Iniciado</b>\n"
                f"PC: {socket.gethostname()}\n"
                f"Usuario: {os.environ.get('USERNAME', 'Unknown')}\n"
                f"IP: {socket.gethostbyname(socket.gethostname())}\n"
                f"PID: {os.getpid()}\n"
                f"Intervalo: {self.config['send_interval']}s\n"
                f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
        except Exception as e:
            self.logger.error(f"Error notificando inicio: {e}")

        self.running = True

        # Crear archivo de lock
        lock_file = self.data_dir / "monitor.lock"
        try:
            with open(lock_file, "w") as f:
                f.write(str(os.getpid()))
        except:
            pass

        # Enviar reporte inmediatamente al iniciar
        self.run_cycle()

        try:
            while self.running:
                time.sleep(60)  # Chequear cada minuto
                self.run_cycle()

        except KeyboardInterrupt:
            self.logger.info("Interrumpido por usuario")
        except Exception as e:
            self.logger.error(f"Error fatal: {e}", exc_info=True)
        finally:
            self.logger.info("Monitor detenido")
            try:
                lock_file.unlink(missing_ok=True)
            except:
                pass

# ==============================================================================
# FUNCIONES DE UTILIDAD
# ==============================================================================

def is_running():
    """Verifica si ya hay una instancia ejecutándose"""
    current_pid = os.getpid()
    lock_file = Path(CONFIG["data_dir"]) / "monitor.lock"

    if lock_file.exists():
        try:
            with open(lock_file) as f:
                pid = int(f.read().strip())
            if pid != current_pid and psutil.pid_exists(pid):
                return True
        except:
            pass
    return False

def add_to_startup():
    """Agrega el monitor al inicio de Windows"""
    try:
        if getattr(sys, 'frozen', False):
            exe_path = sys.executable
            args = ""
        else:
            exe_path = sys.executable
            script_path = os.path.abspath(__file__)
            args = f'"{script_path}"'

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE)
        winreg.SetValueEx(key, "NetworkMonitor", 0, winreg.REG_SZ, f'{exe_path} {args}')
        winreg.CloseKey(key)
        return True
    except:
        return False

def remove_from_startup():
    """Elimina el monitor del inicio de Windows"""
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE)
        winreg.DeleteValue(key, "NetworkMonitor")
        winreg.CloseKey(key)
        return True
    except:
        return False

def stop_monitor():
    """Detiene el monitor en ejecución"""
    lock_file = Path(CONFIG["data_dir"]) / "monitor.lock"
    if lock_file.exists():
        try:
            with open(lock_file) as f:
                pid = int(f.read().strip())
            psutil.Process(pid).terminate()
            return True, pid
        except:
            return False, None
    return False, None

# ==============================================================================
# PUNTO DE ENTRADA
# ==============================================================================

def main():
    import argparse

    parser = argparse.ArgumentParser(description='Network Monitor - Background')
    parser.add_argument('--daemonized', action='store_true', help='[Interno] Proceso daemon')
    parser.add_argument('--console', '-c', action='store_true', help='Mantener en consola')
    parser.add_argument('--startup-add', action='store_true', help='Agregar al inicio')
    parser.add_argument('--startup-remove', action='store_true', help='Quitar del inicio')
    parser.add_argument('--status', action='store_true', help='Verificar estado')
    parser.add_argument('--stop', action='store_true', help='Detener monitor')
    parser.add_argument('--test', action='store_true', help='Enviar reporte de prueba')

    args = parser.parse_args()

    if args.startup_add:
        if add_to_startup():
            print("Agregado al inicio de Windows")
        else:
            print("Error")
        return

    if args.startup_remove:
        if remove_from_startup():
            print("Eliminado del inicio de Windows")
        else:
            print("Error")
        return

    if args.status:
        if is_running():
            lock_file = Path(CONFIG["data_dir"]) / "monitor.lock"
            with open(lock_file) as f:
                pid = f.read().strip()
            print(f"Ejecutándose (PID: {pid})")
        else:
            print("No está ejecutándose")
        return

    if args.stop:
        success, pid = stop_monitor()
        if success:
            print(f"Detenido (PID: {pid})")
        else:
            print("No se pudo detener")
        return

    if args.test:
        CONFIG["send_interval"] = 0
        monitor = SystemMonitor(CONFIG)
        monitor.run_cycle()
        print("Test completado")
        return

    if args.daemonized:
        hide_console_window()
        if is_running():
            sys.exit(0)
        monitor = SystemMonitor(CONFIG)
        monitor.run_daemon()
        return

    if args.console:
        monitor = SystemMonitor(CONFIG)
        try:
            monitor.run_daemon()
        except KeyboardInterrupt:
            print("\nDetenido")
        return

    # COMPORTAMIENTO POR DEFECTO
    if is_running():
        print("Ya está ejecutándose")
        time.sleep(2)
        return

    if is_running_from_console():
        print("Iniciando en segundo plano...")
        daemonize()
    else:
        hide_console_window()
        monitor = SystemMonitor(CONFIG)
        monitor.run_daemon()

if __name__ == "__main__":
    main()
