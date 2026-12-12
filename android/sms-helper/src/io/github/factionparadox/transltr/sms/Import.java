// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.factionparadox.transltr.sms;

import android.app.Activity;
import android.app.AppOpsManager;
import android.app.Instrumentation;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Process;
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
 * Run by TRANSLTR over USB with `am instrument -w [-e file NAME | -e probe 1] PACKAGE/.Import`.
 *
 * Without arguments it only reports its folder and what Android says about it.
 * With a file, it adds each line of that file (one JSON message per line) to this
 * phone's messages. With probe, it adds one test message and deletes that same
 * message straight away, to prove messages can be added. Every message added is
 * read back, because Android quietly ignores writes it doesn't allow. Nothing
 * else is changed or deleted.
 */
public class Import extends Instrumentation {
    static final String[] SMS = {"address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body"};
    static final String[] MMS = {"msg_box", "date", "date_sent", "read", "seen", "sub", "sub_cs", "ct_t", "m_type",
        "m_id", "tr_id", "m_cls", "v", "pri", "m_size", "exp", "resp_st", "st", "d_rpt", "rr", "read_status",
        "ct_l", "text_only"};
    static final String[] ADDR = {"address", "type", "charset"};
    static final String[] PART = {"seq", "ct", "name", "chset", "cid", "cl", "fn", "cd", "ctt_s", "ctt_t", "text"};

    private String file;
    private boolean probe;

    @Override
    public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        file = arguments == null ? null : arguments.getString("file");
        probe = arguments != null && "1".equals(arguments.getString("probe"));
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
            // For diagnosis only: TRANSLTR goes by whether messages actually get added.
            try {
                out.putString("default", String.valueOf(Telephony.Sms.getDefaultSmsPackage(ctx)));
            } catch (Exception e) {
                out.putString("default", "unknown: " + oneLine(e.toString()));
            }
            try {
                AppOpsManager ops = (AppOpsManager) ctx.getSystemService(Context.APP_OPS_SERVICE);
                out.putString("write_sms", String.valueOf(ops.checkOpNoThrow("android:write_sms", Process.myUid(), me)));
            } catch (Exception e) {
                out.putString("write_sms", "unknown");
            }
            ContentResolver cr = ctx.getContentResolver();
            if (probe) {
                JSONObject test = new JSONObject();
                test.put("address", "TRANSLTR");
                test.put("body", "TRANSLTR test message, deleted straight away");
                test.put("date", System.currentTimeMillis());
                test.put("type", 1);
                test.put("read", 1);
                test.put("seen", 1);
                Uri u = addSms(cr, test);
                int gone = cr.delete(u, null, null);
                out.putString("probe", gone == 1 ? "ok" : "added but not deleted: " + u);
            }
            if (file != null) {
                if (file.contains("/")) throw new Exception("bad file name");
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

    /** Android quietly ignores message writes it doesn't allow, so read each one back. */
    static void mustExist(ContentResolver cr, Uri u, String what) throws Exception {
        if (u == null) throw new Exception(what + " refused");
        long id = -1;
        try {
            id = ContentUris.parseId(u);
        } catch (Exception e) {
            // checked below
        }
        Cursor c = id > 0 ? cr.query(u, new String[] {"_id"}, null, null, null) : null;
        try {
            if (c == null || !c.moveToFirst())
                throw new Exception("Android ignored the " + what + " (it only accepts them from the default SMS app)");
        } finally {
            if (c != null) c.close();
        }
    }

    static Uri addSms(ContentResolver cr, JSONObject o) throws Exception {
        Uri u = cr.insert(Uri.parse("content://sms"), values(o, SMS));
        mustExist(cr, u, "message");
        return u;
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
        mustExist(cr, msg, "picture message");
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
