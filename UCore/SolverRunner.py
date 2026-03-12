import json
import os
import platform
import subprocess
import threading
import time
from typing import Tuple

from PyQt5.QtCore import QObject, pyqtSignal

_exe_name = "Solver.exe" if platform.system() == "Windows" else "Solver"
SOLVER_EXE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'Solver', _exe_name)


class SolverRunner(QObject):
    """
    Encapsule l'appel subprocess à Solver.exe.

    Signaux émis vers UVrpManager (puis relayés vers UMainForm) :
        log_info(str)          → ligne [INFO] ou [OK]
        log_warning(str)       → ligne [WARN]
        log_error(str)         → ligne [ERROR]
        finished(bool, dict)   → (succès, contenu de status.json)
    """

    log = pyqtSignal(str, str)
    progress = pyqtSignal(int)
    finished = pyqtSignal(bool, dict)

    def __init__(self, data:dict):
        super().__init__()
        self.data = data

    # ------------------------------------------------------------------
    # Point d'entrée principal
    # ------------------------------------------------------------------

    def run(self) -> Tuple[bool, dict|None]:
        """
        Construit les arguments depuis `data` (produit par UMainForm),
        lance Solver.exe en subprocess, parse stdout ligne par ligne,
        lit status.json à la fin et émet `finished`.

        Appelé depuis UVrpManager.run() (thread QgsTask).
        """
        args = self._build_args(self.data)
        if args is None:
            return False, None

        time_limit = self.data.get("duration", 30) + 2  # ← récupération du time_limit

        try:
            kwargs = {}
            if platform.system() == "Windows":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **kwargs,
            )

            # --- Thread qui lit stdout en parallèle ---
            def read_stdout():
                for raw_line in proc.stdout:
                    self._parse_stdout_line(raw_line.rstrip())

            stdout_thread = threading.Thread(target=read_stdout, daemon=True)
            stdout_thread.start()

            # --- Timer de progression dans le thread courant ---
            start_time = time.time()
            while proc.poll() is None:  # tant que le process tourne
                elapsed = time.time() - start_time
                progress = min(int(elapsed / time_limit * 100), 99)  # jamais 100 avant la fin réelle
                self.progress.emit(progress)
                time.sleep(1)

            # Attendre que stdout soit entièrement lu
            stdout_thread.join()
            proc.wait()

            # --- Lecture stderr ---
            stderr = proc.stderr.read().strip()
            if stderr:
                self.log.emit("error", f"STDERR :\n{stderr}")

        except FileNotFoundError:
            self.log.emit("error", f"Exécutable introuvable : {SOLVER_EXE}")
            return False, None
        except Exception as e:
            self.log.emit("error", f"Erreur subprocess inattendue : {e}")
            return False, None

        # --- Fin : 100% ---
        self.progress.emit(100)

        # --- Lecture status.json ---
        status = self._read_status(self.data["export_path"])
        return status.get("success", False), status

    # ------------------------------------------------------------------
    # Construction des arguments CLI
    # ------------------------------------------------------------------

    def _build_args(self, data: dict) -> list[str] | None:
        """
        Traduit le dict `data` (issu de UMainForm) en liste d'arguments
        pour Solver.py. Retourne None et émet log_error si un champ
        obligatoire est manquant.
        """
        # Champs obligatoires
        for key in ("input_csv_path", "matrix_csv_path", "export_path", "solver_mode", "duration"):
            if not data.get(key):
                self.log.emit("error",f"Paramètre manquant pour le solver : '{key}'")
                return None

        mode_map = {1: "tsp-path", 2: "tsp-loop", 3: "vrp-dist", 4: "vrp-loops", 5: "vrp-maxpoints"}
        mode = mode_map.get(data["solver_mode"])
        if mode is None:
            self.log.emit("error",f"Mode solver inconnu : {data['solver_mode']}")
            return None

        args = [
            SOLVER_EXE,
            "--mode", mode,
            "--input", data["input_csv_path"],
            "--matrix", data["matrix_csv_path"],
            "--output_dir", data["export_path"],
            "--time_limit", str(data["duration"]),
        ]

        # Paramètres optionnels selon le mode
        optiaonnal_arg = data.get("mode_info")

        if data["solver_mode"] == 3:
            args += ["--max_km", str(optiaonnal_arg)]
        elif data["solver_mode"] == 4:
            args += ["--loops", str(optiaonnal_arg)]
        elif data["solver_mode"] == 5:
            args += ["--max_points", str(optiaonnal_arg)]

        return args

    # ------------------------------------------------------------------
    # Parsing stdout
    # ------------------------------------------------------------------

    def _parse_stdout_line(self, line: str) -> None:
        """Dispatche chaque ligne stdout de Solver.py vers le bon signal."""
        if line.startswith("[OK]"):
            self.log.emit("success",line[6:].strip())

        elif line.startswith("[INFO]"):
            self.log.emit("info",line[7:].strip())

        elif line.startswith("[WARN]"):
            self.log.emit("warning",line[7:].strip())

        elif line.startswith("[ERROR]"):
            self.log.emit("error",line[8:].strip())

        elif line:
            # Ligne non préfixée (ne devrait pas arriver, mais on la logue quand même)
            self.log.emit("info",line)

    # ------------------------------------------------------------------
    # Lecture status.json
    # ------------------------------------------------------------------

    def _read_status(self, output_dir: str) -> dict:
        """
        Lit status.json produit par Solver.py.
        Retourne un dict d'erreur si le fichier est absent
        (le solver a probablement crashé avant de l'écrire).
        """
        status_path = os.path.join(output_dir, "status.json")

        if not os.path.exists(status_path):
            msg = "status.json introuvable — le solver a probablement crashé. Vérifiez les logs."
            self.log.emit("error",msg)
            return {"success": False, "error": msg}

        try:
            with open(status_path, encoding="utf-8") as f:
                status = json.load(f)
        except json.JSONDecodeError as e:
            msg = f"status.json illisible : {e}"
            self.log.emit("error",msg)
            return {"success": False, "error": msg}

        if not status.get("success"):
            self.log.emit("error",f"Solver en erreur : {status.get('error')}")

        return status
