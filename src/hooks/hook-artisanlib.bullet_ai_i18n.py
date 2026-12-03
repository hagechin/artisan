"""Bundle Roast AI language catalogues on every PyInstaller platform."""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files('artisanlib', includes=['roast_ai_locales.json'])
