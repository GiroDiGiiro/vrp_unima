import csv
from typing import List, Dict
from qgis._core import (
    QgsVectorLayer, QgsFeature, QgsPointXY, QgsGeometry, QgsCoordinateTransform, QgsProject, QgsCoordinateReferenceSystem
)
from PyQt5.QtCore import QObject, pyqtSignal

class CSVToLayer(QObject):
    # ========= SIGNALS =========
    log = pyqtSignal(str, str)

    def __init__(self, csv_path: str):
        super().__init__()
        self.csv_path = csv_path
    # ------------------------
    # Lecture CSV et split loops
    # ------------------------
    def read_csv(self,filename: str) -> List[dict]:
        rows = []
        with open(filename, newline='') as f:
            reader = csv.DictReader(f)
            for r in reader:
                rows.append(r)
        return rows


    def split_by_loop(self,rows: List[dict]) -> Dict[int, List[dict]]:
        loops = {}
        for row in rows:
            loop_id = int(row["loop"])
            if loop_id not in loops:
                loops[loop_id] = []
            loops[loop_id].append(row)
        return loops


    # ------------------------
    # Création des features LineString
    # ------------------------
    def extract_features(self,loops: Dict[int, List[dict]]) -> List[QgsFeature]:
        features = []
        transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance().crs(), QgsProject.instance())
        for loop_id, loop in loops.items():

            points = [
                QgsPointXY(float(row["x"]), float(row["y"]))  # lat, lon → QgsPointXY
                for row in loop
            ]
            point2 = []
            for pt in points:
                pt2 = transform.transform(QgsPointXY(pt.x(), pt.y()))
                point2.append(pt2)
            feat = QgsFeature()
            feat.setGeometry(QgsGeometry.fromPolylineXY(point2))
            feat.setAttributes([loop_id])  # si tu veux stocker l'ID du loop
            features.append(feat)
        return features


    # ------------------------
    # Création de la couche mémoire et ajout des features
    # ------------------------
    def create_memory_layer_with_features(self,
        features: List[QgsFeature],
        layer_name: str = "vrp_itineraire",
        epsg: int = 2154
    ) -> QgsVectorLayer:
        # Créer une couche mémoire LineString avec un champ "loop_id"
        layer_def = f"LineString?crs=epsg:{epsg}&field=loop_id:int"
        mem_layer = QgsVectorLayer(layer_def, layer_name, "memory")
        if not mem_layer.isValid():
            raise RuntimeError("Impossible de créer la couche mémoire.")

        # Ajouter les features
        provider = mem_layer.dataProvider()
        provider.addFeatures(features)
        mem_layer.updateExtents()

        # Ajouter la couche au projet
        QgsProject.instance().addMapLayer(mem_layer)

        return mem_layer

    def export(self):
        rows = self.read_csv(self.csv_path)
        loops = self.split_by_loop(rows)
        features = self.extract_features(loops)
        layer = self.create_memory_layer_with_features(features)
        self.log.emit("success",f"Couche mémoire '{layer.name()}' créée avec {len(features)} features.")


# ------------------------
# Exécution complète
# ------------------------
