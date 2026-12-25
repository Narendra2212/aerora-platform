require("dotenv").config();

const clientId = process.env.APS_CLIENT_ID;
const clientSecret = process.env.APS_CLIENT_SECRET;

if (!clientId || !clientSecret) {
    console.error("ERROR: APS_CLIENT_ID or APS_CLIENT_SECRET is missing from .env");
    process.exit(1);
}

async function main() {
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

    const data = await response.json();

    if (!response.ok) {
        console.error("APS authentication failed.");
        console.error(`HTTP ${response.status}`);
        console.error(data);
        process.exit(1);
    }

    console.log("APS authentication successful.");
    console.log(`Token type: ${data.token_type}`);
    console.log(`Expires in: ${data.expires_in} seconds`);
    console.log(`Scope: ${data.scope}`);
}

main().catch((error) => {
    console.error("Unexpected error:");
    console.error(error.message);
    process.exit(1);
});