"""Network definition used by the exported custom ArcFace checkpoint."""

import torch
from torch import nn
from torchvision import models


class FaceEmbeddingNet(nn.Module):
    """ResNet face encoder matching the architecture used during training."""

    def __init__(self, backbone: str = "resnet50", embedding_size: int = 512, pretrained: bool = False):
        super().__init__()
        self.backbone_name = backbone

        if backbone == "resnet50":
            base = models.resnet50(weights="IMAGENET1K_V2" if pretrained else None)
            feature_size = 2048
        elif backbone == "resnet100":
            base = models.resnet101(weights="IMAGENET1K_V2" if pretrained else None)
            feature_size = 2048
        elif backbone == "mobilenetv3":
            base = models.mobilenet_v3_large(weights="IMAGENET1K_V2" if pretrained else None)
            feature_size = 960
        else:
            raise ValueError(f"Unknown backbone: {backbone}")

        self.features = nn.Sequential(*list(base.children())[:-1]) if backbone.startswith("resnet") else base.features
        self.head = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.BatchNorm1d(feature_size),
            nn.Dropout(p=0.4),
            nn.Linear(feature_size, embedding_size, bias=False),
            nn.BatchNorm1d(embedding_size),
        )

    def forward(self, image: torch.Tensor) -> torch.Tensor:
        features = self.features(image)
        embedding = self.head(features)
        return nn.functional.normalize(embedding, p=2, dim=1)
