// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.content.BroadcastReceiver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.provider.Telephony;
import android.telephony.SmsMessage;

/** A text that arrives while this is briefly the default SMS app is saved, not lost. */
public class SmsDeliver extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {
        SmsMessage[] parts = Telephony.Sms.Intents.getMessagesFromIntent(intent);
        if (parts == null || parts.length == 0) return;
        StringBuilder body = new StringBuilder();
        for (SmsMessage p : parts) body.append(p.getDisplayMessageBody());
        ContentValues v = new ContentValues();
        v.put("address", parts[0].getDisplayOriginatingAddress());
        v.put("body", body.toString());
        v.put("date", System.currentTimeMillis());
        v.put("date_sent", parts[0].getTimestampMillis());
        v.put("type", 1);
        v.put("read", 0);
        v.put("seen", 0);
        ctx.getContentResolver().insert(Uri.parse("content://sms/inbox"), v);
    }
}
