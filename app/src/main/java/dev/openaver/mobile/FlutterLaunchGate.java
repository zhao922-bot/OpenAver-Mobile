package dev.openaver.mobile;

/**
 * Main-thread state owned by one launcher. An Android task can outlive its
 * process, so its previous Flutter result must not be saved with the task.
 */
final class FlutterLaunchGate {
    private boolean launched;

    boolean begin(boolean runtimeReady, boolean taskCenter) {
        if (!runtimeReady || (launched && !taskCenter)) return false;
        launched = true;
        return true;
    }

    boolean acceptCancel(boolean runtimeReady) {
        boolean current = runtimeReady && launched;
        returned();
        return current;
    }

    void returned() {
        launched = false;
    }
}
