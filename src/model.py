import torch
import torch.nn as nn

class LandmarkModel(nn.Module):
    def __init__(self, num_classes=26, input_size=126):
        """
        MLP classifier for ASL fingerspelling.

        input_size=63   → static landmarks only (legacy v1 model)
        input_size=126  → landmarks (63) + velocity deltas (63) — supports J motion
        """
        super(LandmarkModel, self).__init__()
        # Input: 63 or 126 features
        self.fc1 = nn.Linear(input_size, 256)
        self.bn1 = nn.BatchNorm1d(256)
        self.relu1 = nn.ReLU()
        self.dropout1 = nn.Dropout(0.3)

        self.fc2 = nn.Linear(256, 128)
        self.bn2 = nn.BatchNorm1d(128)
        self.relu2 = nn.ReLU()
        self.dropout2 = nn.Dropout(0.2)

        self.fc3 = nn.Linear(128, num_classes)

    def forward(self, x):
        x = self.dropout1(self.relu1(self.bn1(self.fc1(x))))
        x = self.dropout2(self.relu2(self.bn2(self.fc2(x))))
        x = self.fc3(x)
        return x

class HandShapeModel(nn.Module):
    """
    Classifier for one frame: the 63 normalized landmarks, plus the direction of every
    bone and the distances between the finger joints, which it works out itself.
    """
    PARENTS = [0, 1, 2, 3, 0, 5, 6, 7, 0, 9, 10, 11, 0, 13, 14, 15, 0, 17, 18, 19]  # of landmarks 1 to 20
    JOINTS = [4, 8, 12, 16, 20, 5, 9, 13, 17, 6, 10, 14, 18, 3]

    def __init__(self, num_classes, width=256):
        super().__init__()
        first, second = torch.triu_indices(len(self.JOINTS), len(self.JOINTS), 1)
        self.first = [self.JOINTS[i] for i in first]
        self.second = [self.JOINTS[i] for i in second]
        size = 63 + 60 + len(self.first)
        self.layers = nn.Sequential(
            nn.BatchNorm1d(size),
            nn.Linear(size, width), nn.BatchNorm1d(width), nn.ReLU(), nn.Dropout(0.3),
            nn.Linear(width, width // 2), nn.BatchNorm1d(width // 2), nn.ReLU(), nn.Dropout(0.3),
            nn.Linear(width // 2, num_classes),
        )

    def forward(self, x):
        points = x.view(-1, 21, 3)
        bones = points[:, 1:] - points[:, self.PARENTS]
        directions = bones / bones.norm(dim=2, keepdim=True).clamp_min(1e-6)
        palm = (points[:, 9] - points[:, 0]).norm(dim=1, keepdim=True).clamp_min(1e-6)
        distances = (points[:, self.first] - points[:, self.second]).norm(dim=2) / palm
        return self.layers(torch.cat([x, directions.flatten(1), distances.clamp(max=4)], dim=1))

def build_model(checkpoint, num_classes, input_size):
    """The network that a checkpoint's weights belong to, with those weights loaded."""
    if checkpoint.get('arch') == 'handshape':
        model = HandShapeModel(num_classes)
    else:
        model = LandmarkModel(num_classes=num_classes, input_size=input_size)
    model.load_state_dict(checkpoint.get('state_dict', checkpoint))
    return model.eval()

# For backwards compatibility
SignLanguageModel = LandmarkModel

if __name__ == "__main__":
    # Test v2 model (126 input)
    model = LandmarkModel(num_classes=26, input_size=126)
    dummy = torch.randn(32, 126)
    out = model(dummy)
    print("LandmarkModel v2 (velocity):")
    print(model)
    print(f"Output shape: {out.shape} (Batch, Classes)")

    # Test legacy model (63 input)
    model_legacy = LandmarkModel(num_classes=24, input_size=63)
    dummy_legacy = torch.randn(32, 63)
    out_legacy = model_legacy(dummy_legacy)
    print(f"\nLegacy output shape: {out_legacy.shape}")