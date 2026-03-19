# solcelle-tilbud

CLI tool that generates professional PDF quotes for solar panel installations. Danish market defaults.

## Usage

```bash
python3.12 tilbud.py
```

Follow the interactive prompts. PDF is saved to the current directory.

## Configuration

Edit `config.yaml` to change company info, prices, panel specs, and terms.

## Requirements

- Python 3.12
- reportlab (`pip install reportlab`)
- PyYAML (`pip install pyyaml`)
