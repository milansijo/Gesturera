import math
import os
import sys

import torch
import torch.nn as nn
from torch.utils.data import ConcatDataset

# Add the parent directory so this works as a script and as src.train
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data_loader import get_custom_datasets
from src.model import HandShapeModel

MODEL_PATH = os.path.join(os.path.dirname(__file__), '..', 'models', 'landmark_model.pth')
EPOCHS = 30
BATCH_SIZE = 256


def normalize(points):
    """Like normalize_landmarks in the backend: wrist at 0, largest value 1."""
    points = points - points[:, :1]
    return points / points.abs().amax((1, 2), keepdim=True).clamp_min(1e-6)


def vary(points, degrees=20, stretch=0.08, noise=0.015, left_handed=0.4):
    """Random small changes, so the model learns the handshape and not one person's exact pose."""
    n = len(points)
    a, b, c = ((torch.rand(3, n) * 2 - 1) * math.radians(degrees))
    one, zero = torch.ones(n), torch.zeros(n)

    def matrix(*values):
        return torch.stack(values, 1).view(n, 3, 3)

    rotation = (
        matrix(a.cos(), -a.sin(), zero, a.sin(), a.cos(), zero, zero, zero, one)
        @ matrix(one, zero, zero, zero, b.cos(), -b.sin(), zero, b.sin(), b.cos())
        @ matrix(c.cos(), zero, c.sin(), zero, one, zero, -c.sin(), zero, c.cos())
    )
    square = torch.tensor([1, 0.75, 1])  # the pictures are 4:3, and rotating needs equal units
    points = ((points * square) @ rotation.transpose(1, 2)) / square
    points = points * (1 + (torch.rand(n, 1, 3) * 2 - 1) * stretch) + torch.randn_like(points) * noise
    mirrored = points * torch.tensor([-1, 1, 1])
    return normalize(torch.where((torch.rand(n) < left_handed)[:, None, None], mirrored, points))


def tensors(dataset):
    """All handshapes (without velocity) and labels of a dataset."""
    features, labels = zip(*(dataset[i] for i in range(len(dataset))))
    return torch.stack(features)[:, :63].view(-1, 21, 3), torch.stack(labels)


def fit(points, labels, num_classes):
    torch.manual_seed(0)
    model = HandShapeModel(num_classes)
    # Signs with few recordings count a bit more
    counts = torch.bincount(labels, minlength=num_classes).clamp_min(1)
    criterion = nn.CrossEntropyLoss(weight=(counts.float().mean() / counts).sqrt(), label_smoothing=0.05)
    optimizer = torch.optim.AdamW(model.parameters(), weight_decay=0.02)
    batches = len(points) // BATCH_SIZE
    scheduler = torch.optim.lr_scheduler.OneCycleLR(optimizer, 0.006, total_steps=EPOCHS * batches)

    model.train()
    for epoch in range(EPOCHS):
        total = 0.0
        for batch in torch.randperm(len(points))[:batches * BATCH_SIZE].split(BATCH_SIZE):
            optimizer.zero_grad()
            loss = criterion(model(vary(points[batch]).flatten(1)), labels[batch])
            loss.backward()
            optimizer.step()
            scheduler.step()
            total += loss.item()
        if (epoch + 1) % 10 == 0:
            print(f"  Epoch {epoch + 1}/{EPOCHS} | Loss: {total / batches:.4f}")
    return model.eval()


def train_model():
    try:
        train_dataset, val_dataset, classes, _ = get_custom_datasets()
    except FileNotFoundError as e:
        print(f"Error: {e}")
        return

    print("\nChecking on recordings the model hasn't seen")
    model = fit(*tensors(train_dataset), len(classes))
    points, labels = tensors(val_dataset)
    with torch.no_grad():
        right = model(points.flatten(1)).argmax(1) == labels
    print(f"  Accuracy: {right.float().mean():.1%} (same person and session, so expect less in real use)")
    accuracy = sorted((right[labels == i].float().mean().item(), sign) for i, sign in enumerate(classes))
    print("  Weakest signs:", ", ".join(f"{sign} {share:.0%}" for share, sign in accuracy[:5]))

    print("\nTraining on all recordings")
    model = fit(*tensors(ConcatDataset([train_dataset, val_dataset])), len(classes))
    torch.save({
        'arch': 'handshape',
        'state_dict': model.state_dict(),
        'classes': classes,
        'input_size': 63,
    }, MODEL_PATH)
    print(f"  Saved {len(classes)} signs to {os.path.normpath(MODEL_PATH)}")


if __name__ == "__main__":
    train_model()
