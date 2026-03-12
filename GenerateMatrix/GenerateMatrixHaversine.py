import math

from PyQt5.QtCore import QObject, pyqtSignal
from qgis._core import QgsVectorLayer


class GenerateMatrixHaversine(QObject):
    # ========= SIGNALS =========
    log = pyqtSignal(str, str)
    progress = pyqtSignal(int)

    def __init__(self, points_list, parent=None):
        super().__init__(parent)
        self.points_list = points_list

    def haversine(self, lon1: float, lat1: float, lon2: float, lat2: float) -> int:
        """Distance en mètres entre deux points WGS84 (lon/lat en degrés)."""
        R = 6_371_000
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi = math.radians(lat2 - lat1)
        dlam = math.radians(lon2 - lon1)
        a = (math.sin(dphi / 2) ** 2
             + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2)
        return int(2 * R * math.asin(math.sqrt(a)))

    def generate(self) -> dict | None:
        if not self.points_list:
            self.log.emit("error","Impossible de générer la matrice de points :<br>Aucun points n'as été transmis")
            return None
        n = len(self.points_list)
        self.log.emit("info",f"Création de la matrice de distances {n}×{n}...")
        row = []
        for i in range(n):
            column = []
            for j in range(n):
                if i == j:
                    column.append(0)
                else:
                    column.append(self.haversine(
                        self.points_list[i]["x"], self.points_list[i]["y"],
                        self.points_list[j]["x"], self.points_list[j]["y"]
                    ))
            if i % 5 == 0:
                self.progress.emit(int(i / n * 100))
            row.append(column)

        self.log.emit("success","Matrice créée avec succès")
        return row
