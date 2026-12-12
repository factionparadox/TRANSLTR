// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Required for the default SMS app. TRANSLTR only holds that role for a minute or so. */
public class MmsDeliver extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {}
}
