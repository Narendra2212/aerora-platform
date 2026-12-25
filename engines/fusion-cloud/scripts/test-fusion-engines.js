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

    const data = await response.json();

    if (!response.ok) {
        throw new Error(
            `Authentication failed (${response.status}): ${JSON.stringify(data)}`
        );
    }

    return data.access_token;
}

async function main() {
    const accessToken = await getAccessToken();

    const response = await fetch(
        "https://developer.api.autodesk.com/da/us-east/v3/engines",
        {
            headers: {
                "Authorization": `Bearer ${accessToken}`
            }
        }
    );

    const data = await response.json();

    if (!response.ok) {
        console.error("Automation API request failed.");
        console.error(`HTTP ${response.status}`);
        console.error(data);
        process.exit(1);
    }

    console.log("Automation API is reachable.");
    console.log(`Engine count: ${data.data.length}`);
    console.log("");

    for (const engine of data.data) {
        console.log(`- ${engine}`);
    }

    const fusionEngines = data.data.filter(engine =>
        engine.toLowerCase().includes("fusion")
    );

    console.log("");
    console.log(`Fusion engines found: ${fusionEngines.length}`);

    if (fusionEngines.length > 0) {
        for (const engine of fusionEngines) {
            console.log(`  ✓ ${engine}`);
        }
    } else {
        console.log("  No Fusion engine was returned by this endpoint.");
    }
}

main().catch((error) => {
    console.error("Unexpected error:");
    console.error(error.message);
    process.exit(1);
});