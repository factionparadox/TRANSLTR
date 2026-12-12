// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.app.Service;
import android.content.Intent;
import android.os.IBinder;

/** Required for the default SMS app; does nothing. */
public class Respond extends Service {
    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        stopSelf(id);
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
