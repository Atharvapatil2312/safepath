/* =========================================
   SafePath Notification Service Worker
========================================= */

self.addEventListener("push", function(event) {

    let data = {
        title: "SafePath Nearby Danger Alert",
        body: "A new safety hazard has been reported nearby.",
        url: "/map"
    };

    if (event.data) {

        try {

            data = event.data.json();

        } catch (error) {

            data.body = event.data.text();
        }
    }

    event.waitUntil(

        self.registration.showNotification(

            data.title || "SafePath Nearby Danger Alert",

            {
                body:
                    data.body ||
                    "A new safety hazard has been reported nearby.",

                tag: "safepath-nearby-danger",

                renotify: true,

                data: {
                    url: data.url || "/map"
                }
            }
        )
    );
});


/* =========================================
   Notification Click
========================================= */

self.addEventListener("notificationclick", function(event) {

    event.notification.close();

    const targetUrl =
        event.notification.data &&
        event.notification.data.url
            ? event.notification.data.url
            : "/map";

    event.waitUntil(

        clients.matchAll({

            type: "window",

            includeUncontrolled: true

        }).then(function(clientList) {

            for (const client of clientList) {

                if ("focus" in client) {

                    client.navigate(targetUrl);

                    return client.focus();
                }
            }

            if (clients.openWindow) {

                return clients.openWindow(targetUrl);
            }
        })
    );
});