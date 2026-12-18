# Heating Control Package (`zap`)

Управление двумя радиаторными термоголовками **Moes TV01-ZB** (`climate.radiator_back_zap` и `climate.radiator_left_zap`) в комнате `zap` от комнатного мультисенсора **Wirenboard** (`sensor.sensor_zap_temperature`) с целевой температурой по умолчанию **`25.0 °C`**.

---

## Архитектура

Решение разделено на два неконфликтующих слоя (строгий принцип **Single-Writer**):

1. **Контур терморегуляции — готовая интеграция [`Versatile Thermostat`](https://github.com/jmcollin78/versatile_thermostat) (`over_climate`, v12.1.1):**
   - Создаёт единый термостат комнаты `climate.heating_zap` с шагом `0.5 °C` и пресетом по умолчанию **`Comfort = 25.0 °C`** (`Eco = 22.0 °C`, `Boost = 26.5 °C`, `Frost = 15.0 °C`).
   - Источник температуры комнаты: `sensor.sensor_zap_temperature` (уличная температура: `sensor.yandex_pogoda_temperature`).
   - Управляемые устройства: `climate.radiator_back_zap` и `climate.radiator_left_zap`.
   - **Auto-regulation (`Strong`, `dtemp = 0.5 °C`, `period = 10 мин`, `auto_regulation_use_device_temp: false`, `sync_device_internal_temp: false`):** ПИ-регулятор плавно смещает уставку обеих головок в диапазоне `20..30 °C` (`±5 °C` от цели) строго по ошибке комнатного датчика `sensor.sensor_zap_temperature` без положительной обратной связи от горячей трубы и без частой записи калибровки в Zigbee (не чаще раза в 10 минут при сдвиге `>= 0.5 °C`).
   - **Auto-start/stop (`Medium`):** при устойчивом перегреве комнаты выше уставки переводит обе головки в `hvac_mode: off` (включается аппаратный `heating_stop` / `HS` — клапаны закрыты на 100%, расход батареек 0); при остывании комнаты к цели возвращает в `heat`.
   - **Учёт окон:** использует `binary_sensor.heating_zap_window_open` (срабатывает только при открытии приводов Drivent `>= 25%`, не мешая фоновой приточной вентиляции по CO₂ на `2–24%`).

2. **Аппаратная обвязка Moes TV01-ZB — `packages/heating/heating_control.yaml`:**
   - **Никогда** не изменяет `hvac_mode` и `temperature` головок (исключает гонки с `Versatile Thermostat`).
   - `automation.heating_zap_device_enforcer`: пока головка в состоянии `heat`, удерживает `preset_mode: manual` (защита от сброса в заводское расписание `auto` после замены батареек), выключает встроенные `open_window` и `frost_protection` головки, держит `local_temperature_calibration = 0.0 °C` и нормализует резервные внутренние пресеты (`25 / 22 / 18 / 15 °C`). В состоянии `off` (`HS`) соблюдает полную радиотишину.
   - `automation.heating_zap_trv_poll`: раз в 30 минут запрашивает обновление `local_temperature` через `switch.radiator_*_online`, **только** если головка в `heat` и молчала `>= 25` минут (официальная рекомендация Zigbee2MQTT для Moes TV01-ZB).
   - `automation.heating_zap_valve_error_alert` / `heating_zap_valve_error_clear`: уведомление в Telegram через `script.notify_dispatch` (`p2_maintenance`), если `sensor.radiator_*_error_status > 0` (`F1`/`F2`/`F3`) держится дольше 2 минут.

---

## Сущности пакета

| Entity ID | Тип | Назначение |
|---|---|---|
| `climate.heating_zap` | Climate (VTherm) | Главный термостат комнаты `zap` (по умолчанию `25.0 °C`, от `sensor.sensor_zap_temperature`) |
| `binary_sensor.heating_zap_window_open` | Template Binary Sensor | Залповое открытие окон Drivent (`>= 25%`) |
| `input_boolean.heating_zap_back_error_warned` | Input Boolean | Флаг отправленного алерта ошибки задней головки |
| `input_boolean.heating_zap_left_error_warned` | Input Boolean | Флаг отправленного алерта ошибки левой головки |
| `automation.heating_zap_device_enforcer` | Automation | Сторож `manual`, `calibration=0` и отключения встроенного `open_window` |
| `automation.heating_zap_trv_poll` | Automation | Щадящий 30-минутный опрос температуры активных головок |
| `automation.heating_zap_valve_error_alert` | Automation | Уведомление об ошибках привода `F1`/`F2`/`F3` |
| `automation.heating_zap_valve_error_clear` | Automation | Сброс уведомления после устранения ошибки привода |

---

## Установка и проверка

1. Установить `custom_components/versatile_thermostat` (v12.1.1+) в `/config/custom_components/versatile_thermostat`.
2. Скопировать `packages/heating/` в `/config/packages/heating/`.
3. Проверить конфигурацию (`POST /api/config/core/check_config`) и перезапустить Home Assistant Core (для регистрации новой интеграции и trigger-based template binary sensor).
4. Создать/проверить запись `Versatile Thermostat` (`Heating Zap`, тип `over_climate`, датчик `sensor.sensor_zap_temperature`, пресет `Comfort = 25.0 °C`).
