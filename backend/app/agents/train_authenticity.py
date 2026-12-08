"""Train a lightweight PyTorch CNN to classify original vs. fake/tampered documents."""

import io
import random
from pathlib import Path

import torch
import torch.nn as nn
from PIL import Image, ImageFilter
from torch.utils.data import DataLoader, Dataset


class AuthenticityCNN(nn.Module):
    """Compact 3-block CNN for 128x128 RGB document authenticity classification."""

    def __init__(self) -> None:
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv2d(3, 16, 3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(16, 32, 3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(32, 64, 3, padding=1),
            nn.ReLU(),
            nn.AdaptiveAvgPool2d((4, 4)),
        )
        self.classifier = nn.Sequential(
            nn.Flatten(),
            nn.Linear(64 * 4 * 4, 64),
            nn.ReLU(),
            nn.Linear(64, 2),  # 0 = original, 1 = fake/tampered
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.classifier(self.features(x))


def _make_fake(img: Image.Image) -> Image.Image:
    """Simulate common forgery/duplicate artifacts: heavy JPEG, blur, or splice."""
    choice = random.choice(["jpeg", "blur", "splice"])
    if choice == "jpeg":
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=random.randint(8, 22))
        buf.seek(0)
        return Image.open(buf).convert("RGB")
    if choice == "blur":
        return img.filter(ImageFilter.GaussianBlur(radius=random.uniform(1.5, 3.0)))
    # splice: paste a shifted patch
    w, h = img.size
    out = img.copy()
    patch = img.crop((0, 0, w // 2, h // 4))
    out.paste(patch, (w // 4, h // 2))
    return out


def image_to_tensor(img: Image.Image) -> torch.Tensor:
    img = img.convert("RGB").resize((128, 128))
    arr = list(img.getdata())
    t = torch.tensor(arr, dtype=torch.float32).view(128, 128, 3).permute(2, 0, 1) / 255.0
    return t


class FormAuthDataset(Dataset):
    def __init__(self, paths: list[Path]) -> None:
        self.samples: list[tuple[torch.Tensor, int]] = []
        for p in paths:
            img = Image.open(p).convert("RGB")
            self.samples.append((image_to_tensor(img), 0))
            self.samples.append((image_to_tensor(_make_fake(img)), 1))

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, int]:
        return self.samples[idx]


def train(
    data_dir: str = "../data/datasets/funsd_forms",
    out_path: str = "./data/models/doc_authenticity.pt",
    epochs: int = 6,
) -> None:
    paths = sorted(Path(data_dir).glob("*.png"))
    if not paths:
        raise FileNotFoundError(f"No PNGs found in {data_dir}")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    ds = FormAuthDataset(paths)
    loader = DataLoader(ds, batch_size=32, shuffle=True)

    model = AuthenticityCNN().to(device)
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    loss_fn = nn.CrossEntropyLoss()

    for epoch in range(1, epochs + 1):
        model.train()
        correct = total = 0
        for x, y in loader:
            x, y = x.to(device), y.to(device)
            opt.zero_grad()
            logits = model(x)
            loss = loss_fn(logits, y)
            loss.backward()
            opt.step()
            correct += (logits.argmax(1) == y).sum().item()
            total += len(y)
        print(f"Epoch {epoch}/{epochs} | acc={correct / total:.3f}")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), out)
    print(f"Saved model to {out.resolve()}")


if __name__ == "__main__":
    train()
