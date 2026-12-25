require("dotenv").config();

const clientId = process.env.APS_CLIENT_ID;
const clientSecret = process.env.APS_CLIENT_SECRET;

if (!clientId || !clientSecret) {
    console.error("ERROR: APS credentials are missing from .env");
    process.exit(1);
}

async function getAccessToken() {
    const credentials = Buffer
        .from(`${clientId}:${clientSecret}`)
        .toString("base64");

    const response = await fetch(
        "https://developer.api.autodesk.com/authentication/v2/token",
        {
            method: "POST",
            headers: {
                "Content-Type": "application/x-www-form-urlencoded",
                "Authorization": `Basic ${credentials}`
            },
            body: new URLSearchParams({
                grant_type: "client_credentials",
                scope: "code:all"
            })
        }
    );

    const text = await response.text();

    if (!response.ok) {
        throw new Error(
            `Authentication failed (${response.status}): ${text}`
        );
    }

    const data = JSON.parse(text);
    return data.access_token;
}

async function main() {
    const accessToken = await getAccessToken();

    const nickname = clientId;

    const url =
        `https://developer.api.autodesk.com/da/us-east/v3/activities/` +
        `${encodeURIComponent(nickname)}.FusionCloudAgent+prod`;

    const response = await fetch(url, {
        headers: {
            "Authorization": `Bearer ${accessToken}`,
            "Accept": "application/json"
        }
    });

    const text = await response.text();

    console.log(`HTTP status: ${response.status}`);
    console.log(`Content-Type: ${response.headers.get("content-type")}`);
    console.log("Response body:");

    if (text.length === 0) {
        console.log("(empty response body)");
    } else {
        console.log(text);
    }
}

main().catch(error => {
    console.error("Unexpected error:");
    console.error(error.message);
    process.exit(1);
});