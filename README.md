# Earth Analyzer

Draw a box anywhere on Earth and get a full land report from satellite data: vegetation health,
carbon and CO₂ from deforestation, a deforestation timeline, water quality and eutrophication,
air pollution, climate trends, terrain, population, every Sentinel-2 band, and AI tools
(land zones, look-alike search, change detection, your own classifier, a 30 m carbon map).

This repository holds the **public website** version. It runs on Render's free tier and uses
Google Earth Engine through the owner's project, with fair-use limits per visitor. Visitors need no
account.

## Settings

The website reads these environment variables (on Render: the service's **Environment** page):

| Variable | Default | Meaning |
|---|---|---|
| `EE_SERVICE_ACCOUNT_KEY` | (required, secret) | Google service-account key (JSON) for Earth Engine |
| `MAX_AREA_KM2` | 100000 | Largest box a visitor can analyze |
| `MAX_PERIOD_YEARS` | 5 | Longest date range |
| `VISITOR_UNITS_PER_HOUR` | 100 | Budget per visitor per hour (a full 10-part report costs 20) |
| `DAILY_UNITS` | 2000 | Budget for everyone together per UTC day |

Data: Copernicus Sentinel, NASA, USGS, ESA, Google and others, via Google Earth Engine
(noncommercial use). Estimates are screening-grade, not official measurements.
