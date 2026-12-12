// SPDX-License-Identifier: GPL-3.0-or-later
package org.localmigration.companion;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.database.Cursor;
import android.net.Uri;
import android.provider.Telephony;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.zip.*;

/** Read-only SMS/MMS exporter. Never requests the default SMS role or writes providers.
 * Archive follows the documented SMS Import / Export v2 layout. Compatibility must
 * be verified on Android before using the output as the only backup. */
final class MessageExport {
    private static final int MAX_RECORDS = 200000;
    private static final int MAX_LINE = 4 * 1024 * 1024;
    private final ContentResolver resolver;
    private int sms, mms, attachments;
    MessageExport(ContentResolver resolver) { this.resolver = resolver; }
    private Cursor query(Uri uri, String[] projection) throws IOException {
        Cursor c = resolver.query(uri, projection, null, null, null);
        if (c == null) throw new IOException("Message provider returned no cursor");
        return c;
    }
    private static JSONObject row(Cursor c) throws JSONException, IOException {
        JSONObject o = new JSONObject();
        for (int i=0; i<c.getColumnCount(); i++) {
            if (c.isNull(i)) continue;
            String name=c.getColumnName(i);
            if(c.getType(i)==Cursor.FIELD_TYPE_BLOB) throw new IOException("Unsupported provider BLOB; use SMS Import / Export instead");
            o.put(name,c.getString(i));
        }
        return o;
    }
    private static long id(JSONObject o) throws JSONException, IOException {
        long n=o.getLong("_id"); if(n<0)throw new IOException("Invalid provider ID"); return n;
    }
    private static void line(OutputStream out, JSONObject o) throws IOException {
        byte[] b=o.toString().getBytes(StandardCharsets.UTF_8);
        if(b.length>MAX_LINE)throw new IOException("Message metadata too large");
        out.write(b);out.write('\n');
    }
    private static Uri uri(long message, String suffix) {return Uri.parse("content://mms/"+message+"/"+suffix);}
    private void copyPart(ZipOutputStream zip, long partId, String name) throws IOException {
        Uri part=ContentUris.withAppendedId(Uri.parse("content://mms/part"),partId);
        try(InputStream in=resolver.openInputStream(part)){
            if(in==null)throw new IOException("MMS attachment unavailable");
            zip.putNextEntry(new ZipEntry("data/"+name));
            byte[] b=new byte[65536]; int n; while((n=in.read(b))!=-1)zip.write(b,0,n);
            zip.closeEntry();attachments++;
        }
    }
    private JSONObject mmsRow(Cursor c, ZipOutputStream zip) throws Exception {
        JSONObject o=row(c); long message=id(o);
        JSONObject sender=null; JSONArray recipients=new JSONArray(), parts=new JSONArray();
        try(Cursor addresses=query(uri(message,"addr"),null)){
            while(addresses.moveToNext()){
                JSONObject a=row(addresses);int type=a.getInt("type");
                if(type==137){if(sender!=null)throw new IOException("Multiple MMS senders; use upstream exporter");sender=a;}
                else if(type==151||type==130||type==129)recipients.put(a);
                else throw new IOException("Unknown MMS address type; use upstream exporter");
            }
        }
        // Incomplete notification/report PDUs are not safe to reconstruct as ordinary messages.
        if(sender==null || recipients.length()==0)throw new IOException("Incomplete MMS address metadata; use upstream exporter");
        try(Cursor pc=query(uri(message,"part"),null)){
            while(pc.moveToNext()){
                JSONObject p=row(pc);long part=id(p);
                if(!p.optString("_data","").isEmpty()){
                    String name="m"+message+"-p"+part+".bin";
                    copyPart(zip,part,name);
                    // Importer associates binary data by basename, not original absolute path.
                    p.put("_data",name);
                } else if(!p.has("text")) throw new IOException("MMS part has neither text nor readable binary data");
                parts.put(p);
            }
        }
        if(parts.length()==0)throw new IOException("MMS has no parts; use upstream exporter");
        return o.put("__sender_address",sender).put("__recipient_addresses",recipients).put("__parts",parts);
    }
    /** Build the archive in private cache first; never publish a partial export as successful. */
    String export(File cache, Uri destination) throws Exception {
        File metadata=File.createTempFile("messages-", ".ndjson",cache);
        File archive=null;
        try {
            archive=File.createTempFile("messages-", ".zip",cache);
            try(OutputStream nd=new BufferedOutputStream(new FileOutputStream(metadata));
                ZipOutputStream zip=new ZipOutputStream(new BufferedOutputStream(new FileOutputStream(archive)))){
                try(Cursor c=query(Telephony.Sms.CONTENT_URI,null)){
                    while(c.moveToNext()){
                        JSONObject o=row(c);if(!o.has("type")||!o.has("address")||!o.has("body")||!o.has("date"))throw new IOException("Unsupported SMS metadata; use upstream exporter");
                        if(++sms>MAX_RECORDS)throw new IOException("Too many messages");line(nd,o);
                    }
                }
                try(Cursor c=query(Telephony.Mms.CONTENT_URI,null)){
                    while(c.moveToNext()){
                        if(++mms+sms>MAX_RECORDS)throw new IOException("Too many messages");line(nd,mmsRow(c,zip));
                    }
                }
                nd.flush();zip.putNextEntry(new ZipEntry("messages.ndjson"));
                try(InputStream in=new FileInputStream(metadata)){byte[] b=new byte[65536];int n;while((n=in.read(b))!=-1)zip.write(b,0,n);}
                zip.closeEntry();
            }
            try(InputStream in=new FileInputStream(archive);OutputStream out=resolver.openOutputStream(destination,"wt")){
                if(out==null)throw new IOException("Cannot open destination document");byte[] b=new byte[65536];int n;while((n=in.read(b))!=-1)out.write(b,0,n);
            }
            return "Exported visible provider records: "+sms+" SMS, "+mms+" MMS, "+attachments+" binary attachments. Verify archive on desktop. RCS and restricted messages are not guaranteed visible; keep upstream backup.";
        }finally{metadata.delete();if(archive!=null)archive.delete();}
    }
}
