import torch
from src.data_loader import CustomLandmarkDataset
from src.model import LandmarkModel

def test_model():
    """The model accepts the dataset's features and returns one score per class."""
    dataset = CustomLandmarkDataset("data/custom_landmarks_v2.csv")
    features = torch.stack([dataset[i][0] for i in range(4)])
    model = LandmarkModel(num_classes=len(dataset.classes), input_size=features.shape[1])
    assert model(features).shape == (4, len(dataset.classes))
