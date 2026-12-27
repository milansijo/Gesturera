import os
import sys

import torch

# Add the parent directory so this works as a script and as src.infer
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.model import build_model
from src.data_loader import get_custom_datasets

MODEL_PATH = os.path.join(os.path.dirname(__file__), '..', 'models', 'landmark_model.pth')

def load_model(model_path=MODEL_PATH):
    """Load a checkpoint written by train.py. Returns (model, classes, input_size)."""
    if not os.path.exists(model_path):
        raise FileNotFoundError("Model not found. Please run collect_data.py then train.py")

    checkpoint = torch.load(model_path, map_location='cpu', weights_only=True)
    if 'state_dict' not in checkpoint or 'classes' not in checkpoint:
        raise ValueError(f"{model_path} is not a landmark model checkpoint (see train.py)")
    classes = checkpoint['classes']
    input_size = checkpoint.get('input_size', 63)  # default 63 for legacy models

    return build_model(checkpoint, len(classes), input_size), classes, input_size

def predict(model, classes, features):
    """Predict the sign for one feature vector (as long as the model's input_size)."""
    with torch.no_grad():
        output = model(features.unsqueeze(0))
    return classes[torch.argmax(output, dim=1).item()]

def main(total=10):
    model, classes, input_size = load_model()
    _, val_dataset, dataset_classes, _ = get_custom_datasets()
    total = min(total, len(val_dataset))
    correct = 0
    for i in range(total):
        features, label = val_dataset[i]
        true_sign = dataset_classes[label]
        pred_sign = predict(model, classes, features[:input_size])
        print(f"Sample {i+1}: True: {true_sign}, Predicted: {pred_sign}")
        correct += pred_sign == true_sign
    print(f"Accuracy on {total} dataset samples it was trained on: {correct/total*100:.2f}%")
    return correct / total

if __name__ == "__main__":
    main()
