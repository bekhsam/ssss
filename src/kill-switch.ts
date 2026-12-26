export interface EmergencyEvent {
  reason: string;
  message?: string;
}

export class KillSwitch {
  private emergencyCallbacks: Array<(e: EmergencyEvent) => void> = [];
  private isStopped = false;

  onEmergency(callback: (e: EmergencyEvent) => void): void {
    this.emergencyCallbacks.push(callback);
  }

  reportError(code: string, message: string): void {
    this.stop({ reason: code, message });
  }

  private stop(event: EmergencyEvent): void {
    this.isStopped = true;
    this.emergencyCallbacks.forEach(cb => cb(event));
  }

  isStopped_(): boolean {
    return this.isStopped;
  }
}
