# Safe deployment checklist

1. Do **not** stop the existing monitors while preparing the repository.
2. Run syntax checks and unit tests in a separate checkout.
3. Before switching services, snapshot the live databases with SQLite backup API; verify integrity.
4. Confirm each template's `ExecStart` points to the correct directory and database path.
5. Disable/stop legacy services before enabling corresponding template instances.
6. Start the five instances one by one, checking `Found 20 recent videos to inspect` and `Cycle complete`.
7. Check for rate limits; back off if YouTube reports throttling.
8. Generate reports, verify all five channels appear once initial data exists, and verify nginx serves them.
9. Run a restore test from an off-device backup.
10. Only then consider removing obsolete unit files.

## Wi-Fi watchdog

NetworkManager can stop retrying after a failed Wi-Fi handshake, leaving the Pi running but offline. The watchdog checks the network about every 2 minutes. It reconnects after 2 failed checks, reloads the Wi-Fi driver after 4, and reboots after 7, at most once every 6 hours.

```bash
bash scripts/deploy-systemd.sh --wifi-watchdog
sudo systemctl enable --now wifi-watchdog.timer
```

View its activity with `journalctl -u wifi-watchdog.service`. Turn it off with `sudo systemctl disable --now wifi-watchdog.timer`. Rerun the deploy command after changing the script.

## Year by year totals

The hourly monitors only follow each creator's newest videos. A weekly job lists all of their public videos, for the "Year by year" page. It makes about 60 requests in total, 5 seconds apart, and stops if YouTube refuses one. The page keeps showing the last good figures.

```bash
bash scripts/deploy-systemd.sh --catalogue
sudo systemctl enable --now youtube-catalogue.timer
```

The figures start from `baselines/catalogue-2026-12-31.json` and are updated in `data/catalogue.json`. View its activity with `journalctl -u youtube-catalogue.service`. A creator missing from the baseline is skipped.
