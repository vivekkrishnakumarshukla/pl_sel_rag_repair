package demo.tests;

import demo.pages.LoginPage;
import demo.pages.DashboardPage;
import org.testng.Assert;
import org.testng.annotations.Test;

public class LoginJourneyTest {
    private core.DatabaseClient databaseClient = new core.DatabaseClient();
    private api.OrderApiClient orderApiClient = new api.OrderApiClient();
    LoginPage loginPage;
    DashboardPage dashboardPage;

    @Test(dataProvider = "loginData")
    public void validUserCanOpenDashboard(String username, String password) throws Exception {
        loginPage.open("${baseUrl}");
        loginPage.login(username, password);
        Assert.assertEquals(dashboardPage.getDashboardTitle(), "Products");
        databaseClient.findUserStatus(username);
        orderApiClient.getOrderStatusCode("1001");
    }

    @Test
    public void invalidUserGetsError() {
        loginPage.open("${baseUrl}");
        loginPage.login("locked_out_user", "secret_sauce");
        Assert.assertTrue(loginPage.getErrorMessage().contains("locked out"));
    }

    @Test
    public void userCanSubmitLoginFormWithPageSteps() {
        loginPage.open("${baseUrl}");
        loginPage.enterUsername("standard_user");
        loginPage.enterPassword("secret_sauce");
        loginPage.clickLogin();
    }

}
