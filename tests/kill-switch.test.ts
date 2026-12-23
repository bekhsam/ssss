import { KillSwitch } from "../src/kill-switch";

describe("KillSwitch", () => {
  test("fires callback on RPC error", async () => {
    const killSwitch = new KillSwitch();
    const emergency = jest.fn();
    killSwitch.onEmergency(emergency);

    killSwitch.reportError("RPC_DISCONNECT", "Connection lost");

    expect(emergency).toHaveBeenCalledWith({
      reason: "RPC_DISCONNECT",
      message: "Connection lost",
    });
  });

  test("marks bot as stopped", async () => {
    const killSwitch = new KillSwitch();
    killSwitch.onEmergency(() => {});

    killSwitch.reportError("TEST", "test");

    expect(killSwitch.isStopped_()).toBe(true);
  });
});
