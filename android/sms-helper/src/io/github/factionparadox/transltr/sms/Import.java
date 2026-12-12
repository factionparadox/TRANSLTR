// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Telephony;
import android.util.Base64;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Run by TRANSLTR over USB with `am instrument -w [-e file NAME] PACKAGE/.Import`.
 *
 * Without a file it only reports the folder TRANSLTR should put message files in.
 * With one, it adds each line of that file (one JSON message per line) to this
 * phone's messages. It never changes or deletes existing messages.
 */
public class Import extends Instrumentation {
    static final String[] SMS = {"address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body"};
    static final String[] MMS = {"msg_box", "date", "date_sent", "read", "seen", "sub", "sub_cs", "ct_t", "m_type",
        "m_id", "tr_id", "m_cls", "v", "pri", "m_size", "exp", "resp_st", "st", "d_rpt", "rr", "read_status",
        "ct_l", "text_only"};
    static final String[] ADDR = {"address", "type", "charset"};
    static final String[] PART = {"seq", "ct", "name", "chset", "cid", "cl", "fn", "cd", "ctt_s", "ctt_t", "text"};

    private String file;

    @Override
    public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        file = arguments == null ? null : arguments.getString("file");
        start();
    }

    @Override
    public void onStart() {
        Bundle out = new Bundle();
        int copied = 0, failed = 0;
        String firstProblem = null;
        try {
            Context ctx = getContext();
            File dir = ctx.getExternalFilesDir(null);
            if (dir == null) throw new Exception("no app storage folder");
            out.putString("dir", dir.getAbsolutePath());
            String me = ctx.getPackageName();
            out.putString("default", String.valueOf(me.equals(Telephony.Sms.getDefaultSmsPackage(ctx))));
            if (file != null) {
                if (!me.equals(Telephony.Sms.getDefaultSmsPackage(ctx)))
                    throw new Exception("not the default SMS app");
                if (file.contains("/")) throw new Exception("bad file name");
                ContentResolver cr = ctx.getContentResolver();
                BufferedReader in = new BufferedReader(
                    new InputStreamReader(new FileInputStream(new File(dir, file)), "UTF-8"));
                try {
                    String line;
                    while ((line = in.readLine()) != null) {
                        if (line.isEmpty()) continue;
                        try {
                            JSONObject o = new JSONObject(line);
                            if ("mms".equals(o.optString("kind"))) addMms(ctx, cr, o);
                            else addSms(cr, o);
                            copied++;
                        } catch (Exception e) {
                            failed++;
                            if (firstProblem == null) firstProblem = e.toString();
                        }
                    }
                } finally {
                    in.close();
                }
            }
            out.putString("copied", String.valueOf(copied));
            out.putString("failed", String.valueOf(failed));
            if (firstProblem != null) out.putString("problem", oneLine(firstProblem));
            finish(Activity.RESULT_OK, out);
        } catch (Exception e) {
            out.putString("error", oneLine(e.toString()));
            finish(Activity.RESULT_CANCELED, out);
        }
    }

    static String oneLine(String s) {
        return s.replace('\n', ' ').replace('\r', ' ');
    }

    static ContentValues values(JSONObject o, String[] allowed) throws Exception {
        ContentValues v = new ContentValues();
        for (String k : allowed) {
            if (!o.has(k) || o.isNull(k)) continue;
            Object x = o.get(k);
            if (x instanceof Number) v.put(k, ((Number) x).longValue());
            else v.put(k, String.valueOf(x));
        }
        return v;
    }

    static void addSms(ContentResolver cr, JSONObject o) throws Exception {
        if (cr.insert(Uri.parse("content://sms"), values(o, SMS)) == null) throw new Exception("message refused");
    }

    static void addMms(Context ctx, ContentResolver cr, JSONObject o) throws Exception {
        JSONObject m = o.getJSONObject("mms");
        JSONArray addrs = o.optJSONArray("addr");
        JSONArray parts = o.optJSONArray("parts");
        Set<String> people = new HashSet<String>();
        JSONArray recipients = o.optJSONArray("recipients");
        if (recipients != null) {
            for (int i = 0; i < recipients.length(); i++) people.add(recipients.getString(i));
        }
        if (people.isEmpty() && addrs != null) {
            // Without the old conversation's members: the sender for received
            // messages, everyone it went to for sent ones.
            boolean received = m.optInt("msg_box", 1) == 1;
            for (int i = 0; i < addrs.length(); i++) {
                JSONObject a = addrs.getJSONObject(i);
                int type = a.optInt("type");
                String address = a.optString("address");
                if (address.isEmpty() || address.equals("insert-address-token")) continue;
                if (received ? type == 137 : type != 137) people.add(address);
            }
        }
        if (people.isEmpty()) throw new Exception("picture message without any phone numbers");
        ContentValues v = values(m, MMS);
        v.put("thread_id", Telephony.Threads.getOrCreateThreadId(ctx, people));
        Uri msg = cr.insert(Uri.parse("content://mms"), v);
        if (msg == null) throw new Exception("picture message refused");
        try {
            long id = ContentUris.parseId(msg);
            if (addrs != null) {
                for (int i = 0; i < addrs.length(); i++) {
                    ContentValues a = values(addrs.getJSONObject(i), ADDR);
                    a.put("msg_id", id);
                    if (cr.insert(Uri.parse("content://mms/" + id + "/addr"), a) == null)
                        throw new Exception("address refused");
                }
            }
            if (parts != null) {
                for (int i = 0; i < parts.length(); i++) {
                    JSONObject p = parts.getJSONObject(i);
                    ContentValues pv = values(p, PART);
                    pv.put("mid", id);
                    Uri part = cr.insert(Uri.parse("content://mms/" + id + "/part"), pv);
                    if (part == null) throw new Exception("attachment refused");
                    if (p.has("data")) {
                        OutputStream os = cr.openOutputStream(part);
                        try {
                            os.write(Base64.decode(p.getString("data"), Base64.DEFAULT));
                        } finally {
                            os.close();
                        }
                    }
                }
            }
        } catch (Exception e) {
            cr.delete(msg, null, null); // no half-copied picture messages
            throw e;
        }
    }
}
