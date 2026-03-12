# GenerateMatrixOSRM.py

import math
import urllib.request
import urllib.parse
import json

from PyQt5.QtCore import QObject, pyqtSignal


class GenerateMatrixOSRM(QObject):

    # ── Signaux ───────────────────────────────────────────────────────
    log    = pyqtSignal(str,str)

    progress    = pyqtSignal(int)

    BASE_URL = "http://router.project-osrm.org/table/v1"

    def __init__(self, points_list: list, profile: str = "driving", parent=None):
        super().__init__(parent)
        self.points_list = points_list
        self.profile = profile

    # ───── Méthode publique principale ─────────────────────────────

    def generate(self) -> list[list[int]] | None:
        if not self.points_list:
            self.log.emit("error","Aucun point transmis à GenerateMatrixOSRM")
            return None

        n = len(self.points_list)
        self.log.emit("info",f"Requête OSRM pour une matrice {n}×{n}...")
        self.progress.emit(10)

        # ── 1. Construction de l'URL ─────────────────────────────────
        coords_str = self._build_coords_string()
        url = f"{self.BASE_URL}/{self.profile}/{coords_str}?annotations=distance"

        self.log.emit("info",f"URL : {url}")
        self.progress.emit(20)

        # ── 2. Appel HTTP ────────────────────────────────────────────
        try:
            data = self._http_get(url)
        except Exception as e:
            self.log.emit("error",f"Erreur réseau OSRM : {e}")
            return None

        self.progress.emit(60)

        # ── 3. Vérification du statut ────────────────────────────────
        if data.get("code") != "Ok":
            self.log.emit("error",
                f"OSRM a retourné une erreur : "
                f"code={data.get('code')} — {data.get('message','')}"
            )
            return None

        # ── 4. Extraction + nettoyage de la matrice ──────────────────
        matrix = self._extract_matrix(data, n)
        if matrix is None:
            return None

        self.progress.emit(90)

        # ── 5. Alertes snap distance ─────────────────────────────────
        self._check_snap_distances(data)

        self.log.emit("success",f"Matrice OSRM {n}×{n} créée avec succès")
        self.progress.emit(100)
        return matrix

    # ────────────────────────────────────────────────────────────────
    # Méthodes privées
    # ────────────────────────────────────────────────────────────────

    def _build_coords_string(self) -> str:
        """
        Construit la chaîne  lon1,lat1;lon2,lat2;...
        OSRM attend longitude EN PREMIER.
        """
        parts = [
            f"{pt['x']},{pt['y']}"   # x = longitude, y = latitude
            for pt in self.points_list
        ]
        return ";".join(parts)

    def _http_get(self, url: str) -> dict:
        """
        Appel HTTP GET simple avec urllib (pas de dépendance externe).
        Lève une exception en cas d'erreur réseau ou HTTP.
        """
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "vrp-unima-qgis-plugin/1.0"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
        return json.loads(raw)

    def _extract_matrix(self, data: dict, n: int) -> list[list[int]] | None:
        """
        Extrait la matrice 'distances' du JSON OSRM.
        - Convertit float → int (mètres entiers, comme Haversine)
        - Remplace les None (chemin inexistant) par une valeur très grande
        - Force la diagonale à 0
        """
        self.log.emit("debug",f"data : {data}<br>distances: {data.get("distances")}")
        raw = data.get("distances")

        if raw is None:
            self.log.emit("error",
                "La réponse OSRM ne contient pas de champ 'distances'.\n"
                "Vérifiez que '?annotations=distance' dans l'url envoyé"
            )
            return None

        # Vérification dimensions
        if len(raw) != n:
            self.log.emit("error",
                f"Matrice OSRM : {len(raw)} lignes reçues, {n} attendues."
            )
            return None

        BIG = 999_999_999  # valeur sentinelle pour chemin inexistant
        matrix = []
        null_count = 0

        for i, row in enumerate(raw):
            int_row = []
            for j, val in enumerate(row):
                if val is None:
                    null_count += 1
                    int_row.append(BIG)
                elif i == j:
                    int_row.append(0)        # diagonale forcée à 0
                else:
                    int_row.append(int(round(val)))
            matrix.append(int_row)

        if null_count > 0:
            self.log.emit("warning",
                f"{null_count} cellule(s) null dans la matrice OSRM "
                f"(chemin routier introuvable). Valeur sentinelle utilisée : {BIG} m."
            )

        return matrix

    def _check_snap_distances(self, data: dict) -> None:
        """
        Avertit si un point a été snappé à plus de 500 m du réseau routier.
        Cela arrive pour des points en zone très rurale ou sur une île.
        """
        SNAP_WARN_M = 500.0
        sources = data.get("sources", [])

        for i, src in enumerate(sources):
            snap_dist = src.get("distance", 0.0)
            if snap_dist > SNAP_WARN_M:
                label = self.points_list[i].get("label", f"pt_{i}")
                self.log.emit("warning",
                    f"Point '{label}' snappé à {snap_dist:.0f} m "
                    f"du réseau routier (nœud : '{src.get('name','?')}')"
                )