# Investment Portfolio Tracker

Moderne Streamlit-App zum Tracken von ETFs, Aktien und Kryptowährungen.

## Features
- BUY/SELL-Transaktionen erfassen
- Portfolio per Button mit **Echtzeitpreisen** aktualisieren (Yahoo Finance / CoinGecko)
- **FIFO-Lot-Berechnung**: gleiche Assets mit unterschiedlichen Kaufpreisen werden separat geführt
- CSV **und Excel** Import (inkl. YUH-Export-Unterstützung)
- Beim Import Trades prüfen und auswählen, welche behalten oder verworfen werden
- Realisierte + unrealisierte Gewinne/Verluste je Asset und je Kauf-Lot
- Diagramme für Allokation und Lot-Performance

## Starten
```bash
pip install -r requirements.txt
streamlit run app.py
```
