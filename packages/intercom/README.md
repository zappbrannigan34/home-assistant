# Пакет `intercom` — Голосовой и текстовый интерком + будильник Еве

Пакет и дашборд **«Интерком»** (`dashboards/intercom_dashboard.yaml`, путь `intercom-control`) для регулярной связи по квартире через 4 локальные Яндекс.Станции Мини 2 и срочного вызова Евы, когда её телефон в беззвучном режиме.

## Возможности

1. **Голосовой интерком (рация Push-to-Talk)** на базе готовой интеграции [`Cheerpipe/ha-voice-announcement`](https://github.com/Cheerpipe/ha-voice-announcement) (`v0.11.1`, MIT):
   - Запись голоса прямо из HA Companion App (Android/iOS) или браузера по `https://hass.zapbrannigan.org`.
   - Выбор одной или нескольких колонок (Ева / Зап / Кухня / Новая / Все).
   - Карточка работает с `auto_play: false`: после конвертации записи в MP3 (`ffmpeg` внутри HA) интеграция публикует событие `voice_announcement_recorded`, которое перехватывает `automation.intercom_voice_recording_relay` → `script.intercom_play_voice_with_volume`.
   - Скрипт сохраняет текущую громкость и состояние `mute` каждой выбранной колонки, поднимает громкость до `input_number.intercom_volume` (по умолчанию `100%`), проигрывает запись через локальный `StreamView` (`AlexxIT/YandexStation v3.22.3`), дожидается окончания клипа и возвращает прежнюю громкость.
2. **Текст → голос Алисы** (`script.intercom_say_text`):
   - Произвольный текст на любую колонку или все сразу с громкостью `10–100%` через `media_player.play_media` (`media_content_type: text`, `extra.volume_level`) — локальный Glagol сам возвращает исходную громкость.
3. **Срочно разбудить Еву в 1 нажатие**:
   - `script.intercom_wake_eva_combo`: одновременно объявляет фразу на **Станция Мини ева** (`100%`) и пробивает беззвучный режим / DND на телефоне Евы (`Samsung Galaxy A35`, `notify.mobile_app_eva`, поток `alarm_stream_max` + TTS).
   - `script.intercom_wake_eva_phone`: только пробой беззвучного режима на телефоне Евы.
   - Кнопка быстрого звонка на колонку Евы (`ya-search-app-open://...`, `device_id=M10SHX5007ZSCB`) + кнопка `script.intercom_eva_auto_answer` (`Сними трубку`) для живого двустороннего разговора через приложение Яндекса.
4. **Живой контроль комнаты Евы** на том же экране: `binary_sensor.sensor_eva_occupancy`, `sensor.sensor_eva_occupancy_level`, `binary_sensor.sensor_eva_noise_detected`, `sensor.sensor_eva_noise`, `sensor.sensor_eva_illuminance`, `media_player.yandex_station_m10shx5007zscb`, `person.eva`.

## Сущности

| Entity ID | Тип | Назначение |
|-----------|-----|------------|
| `input_select.intercom_target` | Input Select | Целевая колонка (или «Все колонки») для текстовой озвучки |
| `input_text.intercom_message` | Input Text | Поле ввода произвольной фразы |
| `input_number.intercom_volume` | Input Number | Громкость объявлений и голосового интеркома (`10–100%`) |
| `input_boolean.intercom_voice_boost_volume` | Input Boolean | Поднимать и возвращать громкость для голосовых записей |
| `input_text.intercom_last_log` | Input Text | Краткий лог последнего отправленного объявления |
| `script.intercom_say_text` | Script | Озвучка текста голосом Алисы с автовозвратом громкости |
| `script.intercom_play_voice_with_volume` | Script | Воспроизведение MP3-записи с автоподнятием/возвратом громкости |
| `script.intercom_wake_eva_phone` | Script | Пробой беззвучного режима на телефоне Евы (`alarm_stream_max`) |
| `script.intercom_wake_eva_combo` | Script | Станция Евы `100%` + пробой беззвучного режима на телефоне Евы |
| `script.intercom_eva_auto_answer` | Script | Команда `Сними трубку` на Станцию Евы |
| `automation.intercom_voice_recording_relay` | Automation | Перехват `voice_announcement_recorded` → `script.intercom_play_voice_with_volume` |

## Требования и ограничения

- Установлен `custom_components/voice_announcement` (`Cheerpipe/ha-voice-announcement` `v0.11.1`) и добавлена запись интеграции **Voice Announcement** в *Настройки → Устройства и службы*.
- Открывать HA для записи с микрофона строго по HTTPS (`https://hass.zapbrannigan.org`) — браузер и WebView блокируют микрофон на HTTP.
- Запись и озвучка через `voice_announcement` — **односторонний интерком (рация)**; живой двусторонний разговор в реальном времени идёт через штатный звонок на колонку / «Радионяню» в приложении «Дом с Алисой».
- Для пробоя беззвучного режима на `Samsung Galaxy A35` в HA Companion App у Евы должны быть разрешены уведомления и будильник/звук для канала `alarm_stream_max`.
