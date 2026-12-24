import { alertPriority, levelNames, type AlertMessage } from "./liveAlerts";

interface VoiceOutput {
  speak(text: string, finished: () => void): void;
  cancel(): void;
}

interface Announcement {
  alert: AlertMessage;
  voice: VoiceOutput;
}

export class VoiceAlertQueue {
  private pending: Announcement[] = [];
  private current?: { announcement: Announcement };

  enqueue(alerts: AlertMessage[], voice: VoiceOutput) {
    this.pending.push(...alerts.map(alert => ({ alert, voice })));
    this.pending.sort((a, b) => this.priority(b) - this.priority(a));
    const playing = this.current?.announcement;
    if (playing && this.pending[0] && this.priority(this.pending[0]) > this.priority(playing)) {
      // Keep the interrupted message ahead of later arrivals at its level.
      this.pending.unshift(playing);
      this.pending.sort((a, b) => this.priority(b) - this.priority(a));
      this.current = undefined;
      playing.voice.cancel();
    }
    this.playNext();
  }

  clear() {
    this.pending = [];
    const playing = this.current;
    this.current = undefined;
    playing?.announcement.voice.cancel();
  }

  private priority({ alert }: Announcement) {
    return alertPriority[alert.event.level];
  }

  private playNext() {
    if (this.current) return;
    const announcement = this.pending.shift();
    if (!announcement) return;
    const playback = { announcement };
    this.current = playback;
    const { source, event, feedNumber } = announcement.alert;
    const location = feedNumber == null ? `video ${source}` : `feed ${feedNumber}`;
    announcement.voice.speak(`${levelNames[event.level]}, zone ${event.zone_id}, ${location}`, () => {
      if (this.current !== playback) return;
      this.current = undefined;
      this.playNext();
    });
  }
}
