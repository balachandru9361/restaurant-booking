# Chandru Restaurant

## Scheduled booking expiry

On PythonAnywhere, add a scheduled task to run every five minutes:

```sh
cd /home/<your-username>/<your-project>
/home/<your-username>/.virtualenvs/<your-virtualenv>/bin/python manage.py expire_bookings
```

Replace the paths with the project and virtualenv paths shown in the PythonAnywhere
web app configuration. The command expires unpaid bookings after 15 minutes and
rejects/refunds paid bookings that have had no restaurant response for three hours.
