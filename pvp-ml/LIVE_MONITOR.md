# Local PPO spectator

In the activated training environment, from pvp-ml, use a unique run name.

```powershell
$env:PVP_LIVE = "1"
python -m pvp_ml.run_train_job train --preset Test --name "watch-$(Get-Date -Format yyyyMMdd-HHmmss)" --wait --log --override --num-eval-agent 2
```

The process serves GET http://127.0.0.1:8765/v1/live during training. Poll at about 2 Hz. Browser requests must come from http://127.0.0.1:5173 or http://localhost:5173. The feed is read-only and off by default. Any local process can read it when enabled. Use one monitored job per machine. An occupied port logs a warning and training continues without a new feed. Verify the experiment name.

PVP_LIVE_ENV selects the local environment ID before launch (default 0). Use local rollouts. Remote Ray workers have no shared spectator state. The bounded snapshot contains up to 96 recent decisions, 180 samples per supported TensorBoard scalar and 30 successful checkpoint saves in this process. Frame sequence numbers reveal missed ticks. Age fields are in seconds. Desync truncations do not generate normal end frames. Metrics update on the trainer's own schedule. Model sizes reflect the moment of saving, before potential inference-only conversion.

Checkpoints stay under experiments/<name>/models. TensorBoard logs persist under tensorboard/<name>. The HTTP feed ends when training stops. No gameplay renderer, file download, control commands or public listener are exposed.

Run the standard-library smoke test from pvp-ml with `python -m unittest discover -s test -p test_live_monitor.py`.
