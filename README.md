# jobs-il
1. העלו ל-GitHub. Settings → Pages → Branch main, folder /docs.
2. Actions → scrape → Run workflow (פעם ראשונה). אחר כך רץ אוטומטית ב-08:00 וב-17:00.
3. הריצה נכשלת (ולא כותבת כלום) אם כל המקורות נכשלו או שהתקבלו אפס משרות. הנתונים הקודמים נשמרים, וגיבויים ב-docs/history.
4. סריקה חלקית: האתר מציג חיווי ופירוט מקורות שנכשלו. משרות קיימות מהם נשמרות.
5. בדיקות: python -m unittest discover -s tests -v
6. להוספת חברות: companies.json
