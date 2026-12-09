# NGO Donation and Volunteer Management System

A web application that helps an NGO manage campaigns, donations,
volunteers and reports.

**Technology used:** Python, Flask, MySQL, HTML, CSS and JavaScript.

## 1. Software to install

Install these on your Windows computer:

1.  **Python 3** -- https://www.python.org/downloads/
    -   During installation, select **Add Python to PATH**.
2.  **MySQL Server** -- https://dev.mysql.com/downloads/installer/
    -   Remember the MySQL username and password you create.
3.  **Git** -- https://git-scm.com/downloads (only if you are
    downloading the project from GitHub).
4.  **A web browser** such as Chrome or Edge.
5.  **VS Code** (recommended, for opening and editing the project) --
    https://code.visualstudio.com/

You do not need to install Flask separately. It will be installed from
`requirements.txt`.

## 2. How the project works

1.  A user opens the website in a browser.
2.  The user registers or logs in.
3.  The system gives access according to the user's role.
4.  The application uses MySQL to save and retrieve information.

### Main modules

  -----------------------------------------------------------------------
  Module                              What it does
  ----------------------------------- -----------------------------------
  1\. User Authentication             Registration, login, password
                                      security and user roles.

  2\. Campaign Management             View, create and edit NGO
                                      campaigns.

  3\. Donation Management             Donors make simulated donations and
                                      view donation history.

  4\. Volunteer Management            Admins create and assign tasks;
                                      volunteers accept and update tasks.

  5\. Admin Management                Manage users, view donation records
                                      and campaign reports, and download
                                      reports.
  -----------------------------------------------------------------------

### Extra features

-   Donors can download PDF donation receipts.
-   Campaign admins can post campaign updates with photos.
-   Donors can view updates on the Donation Tracker.
-   Email updates are sent to donors when a campaign update is posted.
-   Volunteers upload photo proof when completing a task and can
    download a PDF certificate.
-   Users can update their profile and use email OTP for password reset.

**Important:** Donations are simulated test transactions only. The
project does not use a real payment gateway and does not charge money.
The PDF receipt is not valid for tax exemption.

If SMTP email settings are not configured, email messages are saved as
`.eml` files in the `outbox` folder instead of being sent.

## 3. Download the project

If you have the project folder already, open that folder in PowerShell.

To download it from GitHub, use:

``` powershell
git clone YOUR_GITHUB_REPOSITORY_URL
cd YOUR_PROJECT_FOLDER
```

Replace the example values with your actual GitHub repository URL and
folder name.

## 4. Set up the project

Open PowerShell inside the project folder.

### Step 1: Create a Python virtual environment

``` powershell
python -m venv venv
```

### Step 2: Activate it

``` powershell
.\venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, run this command in the same PowerShell
window and try activation again:

``` powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

### Step 3: Install project packages

``` powershell
python -m pip install -r requirements.txt
```

### Step 4: Create the environment file

``` powershell
Copy-Item .env.example .env
```

Open `.env` in VS Code or Notepad. Enter your local MySQL details,
especially:

-   `DB_HOST` -- normally `localhost`
-   `DB_PORT` -- normally `3306`
-   `DB_NAME` -- the database name configured for this project
-   `DB_USER` -- your MySQL username
-   `DB_PASSWORD` -- your MySQL password
-   `SECRET_KEY` -- set a private secret value

Use the variable names already present in `.env.example`. Do not share
your `.env` file or upload it to GitHub.

Make sure the MySQL Server service is running before continuing.

## 5. Run the project

In the activated virtual environment, run:

``` powershell
python init_db.py
```

This creates or updates the database tables and adds sample demo data.
If you already have an older project database, the initialization script
is designed to update it while keeping existing users, campaigns and
donations.

Then start the website:

``` powershell
python app.py
```

Open this address in your browser:

**http://127.0.0.1:5000**

Keep the PowerShell window open while using the website. To stop the
server, press `Ctrl + C`.

## 6. Demo login accounts

The initialization script creates these sample accounts.

**Password for all demo accounts:** `Demo@1234`

  Role             Email
  ---------------- ------------------------------
  Donor            `donor@example.com`
  Volunteer        `volunteer@example.com`
  Campaign Admin   `campaign.admin@example.com`
  Platform Admin   `platform.admin@example.com`

These are demo accounts for testing. Change or remove demo credentials
before using the system with real users.

## 7. Basic user workflows

### Donor

1.  Open the campaign list.
2.  Select a campaign.
3.  Log in or register as a donor.
4.  Enter a donation amount and submit the test donation.
5.  View the confirmation, donation history and PDF receipt.
6.  Use Donation Tracker to view campaign updates.

### Volunteer

1.  Register or log in as a volunteer.
2.  Complete your profile, including your city.
3.  View available tasks or tasks assigned to you.
4.  Accept a task and update its progress.
5.  Upload photo proof to complete the task.
6.  Download the completion certificate.

### Campaign Admin

1.  Log in to manage your campaigns.
2.  Create or edit campaigns and manage volunteer tasks.
3.  Post campaign updates and optional photos.
4.  View donation records and reports for your campaigns.

### Platform Admin

1.  Manage users and campaign admins.
2.  Review and approve or reject campaigns.
3.  View donation records and reports across the platform.

## 8. Important project rules

-   Only donors can make donations.
-   Only active campaigns that are open for donations can receive
    donations.
-   A donation cannot exceed the remaining amount needed to reach the
    campaign goal.
-   A campaign goal cannot be reduced below the amount already
    collected.
-   Existing donation records are not changed when campaign details are
    edited.
-   Volunteers and admins cannot make donations.
-   User access is controlled by role.

## 9. Common commands

Run these commands from the project folder:

  Task                         Command
  ---------------------------- ---------------------------------------------
  Create virtual environment   `python -m venv venv`
  Activate environment         `.\venv\Scripts\Activate.ps1`
  Install dependencies         `python -m pip install -r requirements.txt`
  Initialize/update database   `python init_db.py`
  Start website                `python app.py`
  Stop website                 `Ctrl + C`

## 10. Troubleshooting

-   **`python` is not recognized:** Install Python again and select
    **Add Python to PATH**.
-   **Cannot connect to MySQL:** Check that MySQL Server is running and
    that the database settings in `.env` are correct.
-   **Module not found:** Activate the virtual environment and run
    `python -m pip install -r requirements.txt` again.
-   **Website does not open:** Check that `python app.py` is still
    running and open `http://127.0.0.1:5000`.
