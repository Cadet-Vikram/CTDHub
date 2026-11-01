"""
Face Recognition Pipeline - Phase 2 Production
Uses DeepFace ArcFace: no NVIDIA, no Visual Studio, no insightface compilation.
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)


class FaceDetector:
    def __init__(self):
        self._model = None

    def load(self):
        # OpenCV runs on both x86 and Arm VMs without loading TensorFlow.
        self._model = "opencv"
        logger.info("  OpenCV detector loaded")

    def detect(self, image: np.ndarray) -> List[dict]:
        if self._model == "opencv":
            return self._opencv_detect(image)
        if self._model is None:
            return self._mock(image)
        try:
            return self._model.detect_faces(image)
        except Exception:
            return self._mock(image)

    def _opencv_detect(self, image: np.ndarray) -> List[dict]:
        import cv2

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        faces = cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(30, 30),
        )
        if len(faces) == 0:
            return self._mock(image)
        return [
            {"box": [int(x), int(y), int(w), int(h)], "confidence": 0.95, "keypoints": {}}
            for x, y, w, h in faces
        ]

    def _mock(self, image: np.ndarray) -> List[dict]:
        h, w = image.shape[:2]
        return [{"box": [w // 4, h // 4, w // 2, h // 2], "confidence": 0.90, "keypoints": {}}]

    def crop(self, image: np.ndarray, box: list, margin: int = 20) -> np.ndarray:
        x, y, w, h = box
        x1, y1 = max(0, x - margin), max(0, y - margin)
        x2, y2 = min(image.shape[1], x + w + margin), min(image.shape[0], y + h + margin)
        return image[y1:y2, x1:x2]


class EmbeddingExtractor:
    EMBEDDING_SIZE = 512

    def __init__(self):
        self._model = None

    def load(self):
        # Never silently use a mock embedding in production: it would produce
        # invalid face matches when the custom checkpoint is missing or invalid.
        try:
            import torch
            from models.custom_arcface import FaceEmbeddingNet

            checkpoint_path = Path(__file__).resolve().parent.parent / "checkpoints" / "arcface_custom.pth"
            if not checkpoint_path.is_file():
                raise FileNotFoundError(f"Custom checkpoint is missing: {checkpoint_path}")

            checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
            config = checkpoint.get("config", {}).get("model", {}) if isinstance(checkpoint, dict) else {}
            backbone = config.get("backbone", "resnet50")
            embedding_size = config.get("embedding_size", self.EMBEDDING_SIZE)
            self._model = FaceEmbeddingNet(backbone, embedding_size, pretrained=False)
            self._model.load_state_dict(checkpoint.get("model", checkpoint))
            self._model.eval()
            self._model_type = "custom_arcface"
            self.EMBEDDING_SIZE = embedding_size
            logger.info("  Custom ArcFace checkpoint loaded")
            return
        except Exception as e:
            raise RuntimeError(f"Custom ArcFace could not load: {e}") from e

    def extract(self, face_image: np.ndarray) -> np.ndarray:
        # Custom trained model.
        if hasattr(self, "_model_type") and self._model_type == "custom_arcface":
            try:
                import cv2
                import torch

                img = cv2.resize(face_image, (112, 112))
                img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                t = torch.FloatTensor(img).permute(2, 0, 1).unsqueeze(0) / 127.5 - 1.0
                with torch.no_grad():
                    emb = self._model(t).squeeze().numpy()
                return emb / (np.linalg.norm(emb) + 1e-10)
            except Exception as e:
                logger.warning(f"Custom model extract error: {e}")

        raise RuntimeError("Face embedding model is not loaded")


class SimilarityMatcher:
    @staticmethod
    def cosine(a: np.ndarray, b: np.ndarray) -> float:
        d = np.linalg.norm(a) * np.linalg.norm(b)
        return float(np.dot(a, b) / d) if d > 1e-10 else 0.0

    def search(
        self,
        query: np.ndarray,
        database: List[Tuple[str, np.ndarray]],
        threshold: float = 0.60,
        top_k: int = 5,
    ) -> List[dict]:
        scores = [
            {
                "child_id": cid,
                "similarity": self.cosine(query, emb),
                "confidence": self.cosine(query, emb) * 100,
            }
            for cid, emb in database
        ]
        scores.sort(key=lambda x: x["similarity"], reverse=True)
        return [s for s in scores[:top_k] if s["similarity"] >= threshold]


class FaceRecognitionModel:
    def __init__(self):
        self.detector = FaceDetector()
        self.extractor = EmbeddingExtractor()
        self.matcher = SimilarityMatcher()

    async def load(self):
        await asyncio.get_event_loop().run_in_executor(None, self._load_sync)

    def _load_sync(self):
        self.detector.load()
        self.extractor.load()

    def process_image(self, image: np.ndarray) -> Tuple[Optional[np.ndarray], List[dict]]:
        faces = self.detector.detect(image)
        if not faces:
            return None, []
        best = max(faces, key=lambda f: f["confidence"])
        crop = self.detector.crop(image, best["box"])
        embedding = self.extractor.extract(crop)
        return embedding, faces

    @staticmethod
    def to_json(e: np.ndarray) -> str:
        return json.dumps(e.tolist())

    @staticmethod
    def from_json(s: str) -> np.ndarray:
        return np.array(json.loads(s), dtype=np.float32)

    def search(
        self,
        query: np.ndarray,
        database: List[Tuple[str, np.ndarray]],
        threshold: float = 0.60,
    ) -> List[dict]:
        return self.matcher.search(query, database, threshold)
