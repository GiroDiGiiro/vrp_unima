import csv
import os

from PyQt5.QtCore import QObject, pyqtSignal
from qgis.core import (QgsProject, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsPointXY, QgsTask)
from vrp_unima.UCore.CSVToLayer import CSVToLayer
from vrp_unima.UCore.CSVToMapsTxt import CSVToMapsTxt
from vrp_unima.UCore.SolverRunner import SolverRunner


class UVrpTask(QgsTask):
    """
    Gestionnaire principal des différentes actions à réaliser.
    """

    # ========= SIGNALS =========
    log = pyqtSignal(str, str)
    progress = pyqtSignal(int)

    def __init__(self, data: dict):
        super().__init__("VRP Solver", QgsTask.CanCancel)
        self.data = data

    def generate_points_list(self) -> bool:
        try:
            layer = self.data['layer_point']
            project_crs = QgsProject.instance().crs()
            target_crs = QgsCoordinateReferenceSystem("EPSG:4326")

            needs_transform = project_crs.authid() != "EPSG:4326"
            transform = QgsCoordinateTransform(project_crs, target_crs,
                                               QgsProject.instance()) if needs_transform else None

            pt_list = []
            n = layer.featureCount()
            for i, f in enumerate(layer.getFeatures()):
                pt = f.geometry().asPoint()
                if transform:
                    pt = transform.transform(QgsPointXY(pt.x(), pt.y()))

                label = f[self.data['field_label'].name()] if self.data.get('field_label') else f"pt_{f.id()}"

                pt_list.append({
                    "id": f.id(),
                    "label": label,
                    "x": pt.x(),
                    "y": pt.y(),
                    "demand": 1,
                })
                if i % 5 == 0:
                    self.progress.emit(int(i / n * 100))

            # Home — reprojeter depuis le CRS du projet
            home_raw = QgsPointXY(self.data['home_pt_x'], self.data['home_pt_y'])
            home_pt = transform.transform(home_raw) if transform else home_raw

            pt_list.insert(0, {
                "id": -1,
                "label": "home",
                "x": home_pt.x(),
                "y": home_pt.y(),
                "demand": 0,
            })

            self.data['points_list'] = pt_list
            self.log.emit("info", f"{len(pt_list) - 1} points chargés + Home")
            self.progress.emit(100)
            return True

        except Exception as e:
            self.log.emit("error",
                          f"Erreur lors du charegement des points de la couche {self.data['layer_point']} : {e}")
            return False

    def generate_matrix(self) -> bool:
        mode = self.data.get('matrix_type')
        if not mode:
            self.log.emit("error", f"Mode de création de matrice Non Valide <br>Reçus : {mode}")
            return False

        if mode == 1:
            self.log.emit("info", "Matrice généré depuis distance direct")
            from vrp_unima.GenerateMatrix.GenerateMatrixHaversine import GenerateMatrixHaversine
            matrix_generator = GenerateMatrixHaversine(self.data['points_list'])
        elif mode == 2:
            self.log.emit("info", "Matrice générée depuis OSRM (réseau routier réel)")
            from vrp_unima.GenerateMatrix.GenerateMatrixOSRM import GenerateMatrixOSRM
            matrix_generator = GenerateMatrixOSRM(self.data['points_list'], profile="driving")
        elif mode == 3:
            self.log.emit("info", "Matrice généré depuis Qgis")
            from vrp_unima.GenerateMatrix.GenerateMatrixQgis import GenerateMatrixQgis
            points_list = self.data['points_list']
            layer_network = self.data['layer_network']
            tolerance = self.data['tolerance']

            matrix_generator = GenerateMatrixQgis(points_list=points_list, network_layer=layer_network,
                                                  tolerance=tolerance)
        else:
            self.log.emit("error", f"Mode de création de matrice Non Valide <br>Reçus : {mode}")
            return False

        matrix_generator.log.connect(self.log)
        matrix_generator.progress.connect(self.progress)
        matrix = matrix_generator.generate()
        if not matrix:
            self.log.emit("error", "Matrice non valide")
            return False
        self.data['matrix'] = matrix
        return True

    def generate_csv(self) -> bool:
        try:
            self.data['input_csv_path'] = os.path.join(self.data['export_path'], "points.csv")
            self.data['matrix_csv_path'] = os.path.join(self.data['export_path'], "matrix.csv")
            with open(self.data['input_csv_path'], "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["id", "label", "x", "y", "demand"])
                w.writeheader()
                w.writerows(self.data['points_list'])

            with open(self.data['matrix_csv_path'], "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                for row in self.data['matrix']:
                    w.writerow(row)
            return True
        except Exception as e:
            self.log.emit("error", f"Erreur Lors de l'export des csv de traitement: {e}")
            return False

    def run_solver(self) -> bool:

        runner = SolverRunner(self.data)
        # Connecter les signaux de runner aux signaux du manager
        runner.log.connect(self.log)
        runner.progress.connect(self.progress)
        success, status = runner.run()
        self.status = status
        return success

    def run(self) -> bool:  # ← appelé dans le thread worker
        if not self.generate_points_list():
            return False
        if not self.generate_matrix():
            return False
        if not self.generate_csv():
            return False

        return self.run_solver()


    def finished(self, result):  # ← appelé dans le thread UI une fois run() terminé
        if result:

            self.log.emit("info", "Calcul terminé")
            result_csv = self.status.get("result_csv")
            if not result_csv:
                self.log("error", "Impossible de récupérer le fichier CSV issu du traitement")
                return
            # gestions des exports

            if self.data.get('export_memory_layer'):
                self.log.emit("info", "Export du résultat vers Qgis")
                layer_generator = CSVToLayer(result_csv)
                layer_generator.log.connect(self.log)
                layer_generator.export()

            if self.data.get('export_maps_txt'):
                self.log.emit("info", "Export du résultat vers un fichier text au format Maps")
                layer_generator = CSVToMapsTxt(result_csv, os.path.join(self.data["export_path"], "maps.txt"))
                layer_generator.log.connect(self.log)
                layer_generator.export()

            if not self.data.get('export_csv'):
                # Supprimer le fichier csv créer par Solver.py
                os.remove(result_csv)
            else:
                self.log.emit("info", f"CSV résultat exporter vers : {result_csv}")

            points_path = os.path.join(self.data["export_path"], "points.csv")
            matrix_path = os.path.join(self.data["export_path"], "matrix.csv")
            status_path = os.path.join(self.data["export_path"], "status.json")
            if not self.data.get('export_logs'):
                # Supprimer les fichier de traitement et de statuts créer par Solver.py
                os.remove(points_path)
                os.remove(matrix_path)
                os.remove(status_path)

            else:
                self.log.emit("info",
                              f"Fichiers de logs exporter: <br>     points.csv : {points_path}<br>   matrix.csv : {matrix_path}<br>  status.json : {status_path}")
        else:
            self.log.emit("error", "Échec du calcul")
