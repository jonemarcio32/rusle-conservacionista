from qgis.core import QgsProcessingProvider
from .algorithm import RusleConservacionistaAlgorithm


class RusleProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(RusleConservacionistaAlgorithm())

    def id(self):
        return 'rusle_conservacionista'

    def name(self):
        return 'RUSLE Conservacionista'
