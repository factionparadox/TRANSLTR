// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.app.Activity;
import android.os.Bundle;

/** Required for the default SMS app; does nothing. */
public class Compose extends Activity {
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        finish();
    }
}
