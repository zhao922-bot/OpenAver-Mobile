package dev.openaver.mobile;

import static org.junit.Assert.*;

import org.junit.Test;

public class FlutterLaunchGateTest {
    @Test public void cancelledResultOfADeadProcessCannotFinishNewLauncher() {
        FlutterLaunchGate gate = new FlutterLaunchGate();
        assertFalse(gate.begin(false, false));
        assertFalse(gate.acceptCancel(false));
        assertFalse(gate.acceptCancel(true));
        assertTrue(gate.begin(true, false));
        assertFalse(gate.begin(true, false));
        assertTrue(gate.acceptCancel(true));
        assertFalse(gate.acceptCancel(true));
    }

    @Test public void taskCenterCanBeDeliveredToAnExistingWindow() {
        FlutterLaunchGate gate = new FlutterLaunchGate();
        assertTrue(gate.begin(true, false));
        assertTrue(gate.begin(true, true));
        gate.returned();
        assertTrue(gate.begin(true, false));
        assertFalse(gate.acceptCancel(false));
        assertTrue(gate.begin(true, false));
    }
}
