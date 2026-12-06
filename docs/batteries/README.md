# Supported batteries: where each figure comes from

One page per battery HomePower supports (the catalogue in `custom_components/homepower/core/profiles.py`). Each page
says, for every item of data: where it is read from (register, API key or entity), how it is checked and scaled, what
HomePower works out from it, and where it is used (sensors, panel, planning, control, alerts).

| Battery | Vendor | Connection |
|---|---|---|
| [Anker SOLIX Solarbank Max AC](anker-solarbank-max-ac.md) | Anker | Local Modbus TCP |
| [Anker SOLIX Solarbank Max](anker-solarbank-max.md) | Anker | Local Modbus TCP |
| [Anker SOLIX XE AC](anker-xe-ac.md) | Anker | Local Modbus TCP |
| [Anker SOLIX XE](anker-xe.md) | Anker | Local Modbus TCP |
| [Anker SOLIX Solarbank 4 E5000 Pro](anker-e5000-pro.md) | Anker | Local Modbus TCP |
| [Anker SOLIX X1](anker-x1.md) | Anker | Local Modbus TCP |
| [EcoFlow STREAM AC](ecoflow-stream-ac.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM Pro](ecoflow-stream-pro.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM Ultra](ecoflow-stream-ultra.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM Ultra X](ecoflow-stream-ultra-x.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM Max](ecoflow-stream-max.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM AC 5000 / ES5000 (cloud)](ecoflow-stream-ac-5000-cloud.md) | EcoFlow | EcoFlow cloud (developer API) |
| [EcoFlow STREAM 5000 / AC 5000 (local Modbus)](ecoflow-stream-5000-local.md) | EcoFlow | Local Modbus TCP |
| [Victron GX system (read-only)](victron-gx.md) | Other | Local Modbus TCP |
| [Other battery via a Modbus register map](modbus-register-map.md) | Other | Local Modbus TCP |
| [Other battery (Home Assistant entities)](home-assistant-entities.md) | Other | Another integration's entities |

Every reading ends up in HomePower's common model (`core/models.Actual`); the code that fills it is the driver
named on each page (`custom_components/homepower/drivers/`, `adapters/`).
