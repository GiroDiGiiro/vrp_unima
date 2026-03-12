import csv
from typing import List, Tuple, Dict
from PyQt5.QtCore import QObject, pyqtSignal

MAX_POINTS_PER_LINK = 10  # limite Google Maps mobile

class CSVToMapsTxt(QObject):
    # ========= SIGNALS =========
    log = pyqtSignal(str, str)

    def __init__(self, input_csv_path: str,output_csv_path: str):
        super().__init__()
        self.input_csv_path = input_csv_path
        self.output_csv_path = output_csv_path

    def read_csv(self,filename : str)->List[dict]:
        rows = []
        with open(filename) as f:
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

    def extract_lat_long(self,loops: Dict[int,List[dict]]) -> List[List[Tuple[float, float]]]:
        all_lat_long = []
        for i, loop in loops.items():
            lat_long = []
            for row in loop:
                lat_long.append((row['y'], row['x']))
            all_lat_long.append(lat_long)
        return all_lat_long



    def make_str_maps(self, all_lat_long: List[List[Tuple[float, float]]]) -> List[str]:
        all_str = []

        for lat_long in all_lat_long:
            # Découper en segments de MAX_POINTS_PER_LINK,
            segments = []
            i = 0
            while i < len(lat_long):
                segment = lat_long[i: i + MAX_POINTS_PER_LINK]
                segments.append(segment)
                # i += MAX_POINTS_PER_LINK - 1  # -1 pour le chevauchement
                i += MAX_POINTS_PER_LINK   #  Pas de chauvauchement car l'utilisatuer sera déja arrvier au dernier point quand il utilisera le nouveau lien
                if i > len(lat_long):
                    break

            # Générer un lien par segment
            for segment in segments:
                points_as_str = [f"{lat},{lon}" for lat, lon in segment]
                url = "https://www.google.com/maps/dir/" + "/".join(points_as_str)
                all_str.append(url)

        return all_str
    def write_csv(self,path: str, rows: List[str]) -> None:
        with open(path, 'w') as f:
            writer = csv.writer(f)
            for url in rows:
                writer.writerow([url])

    def export(self):
        try:
            row = self.read_csv(filename=self.input_csv_path)
            loops = self.split_by_loop(row)
            all_lat_long = self.extract_lat_long(loops)
            all_str_maps = self.make_str_maps(all_lat_long)
            self.write_csv(path=self.output_csv_path, rows=all_str_maps)
            self.log.emit("success", f"Création du fichier text au format GoogleMaps réussi :'{self.output_csv_path}'<br> créée avec {len(all_str_maps)} trajets au total.")
        except Exception as e:
            self.log.emit("warning", f"Erreur lors de la création du fichier au format GoogleMaps {str(e)}")
